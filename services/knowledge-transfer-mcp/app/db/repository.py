import json
import logging
import threading
from datetime import datetime
from typing import Optional

import numpy as np
from pymongo import MongoClient
from pymongo.errors import OperationFailure

from app.core.config import (
    EMBEDDING_MODEL_NAME,
    MAX_VECTORS_IN_MEMORY,
    MONGO_DB_NAME,
    MONGO_URI,
    VECTORS_COLLECTION,
    WHITELIST_COLLECTION,
    VECTOR_SEARCH_MODE,
    BRUTEFORCE_SCAN_LIMIT,
    VECTOR_INDEX_NAME,
)
from app.core.constants import (
    F_APP_NAME,
    F_FILE_PATH,
    F_FRAMEWORK,
    F_COMMIT_SHA,
    F_LAST_UPDATED,
    F_VECTOR,
    F_QUESTIONS_VECTORS,
    F_SUMMARY_VECTOR,
    F_CHUNK_INDEX,
    F_CHUNK_TEXT,
    F_CHUNK_SUMMARY,
    F_QUESTIONS,
    F_SUMMARY,
    F_FEATURE_FLAGS,
    F_GITHUB_CONTEXT,
    F_JIRA_CONTEXT,
    F_CONFLUENCE_CONTEXT,
    F_DATADOG_CONTEXT,
    F_NX_GRAPH_CONTEXT,
    F_PROJECT_TYPE,
    F_TEAM,
    F_REPO_LINK,
    R_FILE_COUNT,
    R_FILE_SUMMARIES,
    R_COMMIT_SHAS,
    R_FRAMEWORKS,
)
from app.db.similarity import cosine_similarity, top_k_indices

logger = logging.getLogger(__name__)

# Module-level sentinel: None = not yet probed, True = Atlas available, False = bruteforce only.
_atlas_supported: Optional[bool] = None
_atlas_lock = threading.Lock()


class VectorSearchRepository:
    """Read-only access to document_vectors and whitelisted_repositories."""

    def __init__(self) -> None:
        self._client = MongoClient(MONGO_URI)
        self._db = self._client[MONGO_DB_NAME]
        self._vectors = self._db[VECTORS_COLLECTION]
        self._whitelist = self._db[WHITELIST_COLLECTION]
        self._model = None  # lazy-loaded on first search call
        self._model_lock = threading.Lock()

    def _get_model(self):
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer
                    self._model = SentenceTransformer(EMBEDDING_MODEL_NAME)
        return self._model

    # ------------------------------------------------------------------
    # search_codebase — dispatches to Atlas or brute-force based on mode
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        app_name: Optional[str] = None,
        top_k: int = 10,
        framework: Optional[str] = None,
    ) -> list[dict]:
        """
        Find the most relevant documents for the given query.

        Dispatches based on VECTOR_SEARCH_MODE:
          - "atlas"      — use MongoDB $vectorSearch (requires Atlas or Atlas Local).
          - "bruteforce" — load docs into memory, rank with cosine similarity.
          - "auto"       — try Atlas first; fall back to bruteforce on OperationFailure.

        Multi-vector scoring (content + questions + summary) is only available in
        bruteforce mode. In atlas mode, results are ranked by the Atlas ANN score
        against the content vector only.
        """
        global _atlas_supported

        query_vec = np.array(self._get_model().encode(query), dtype=np.float32)

        if VECTOR_SEARCH_MODE == "atlas":
            return self._atlas_search(query_vec, app_name, top_k, framework)

        if VECTOR_SEARCH_MODE == "bruteforce":
            return self._bruteforce_search(query_vec, app_name, top_k, framework)

        # "auto" mode
        if _atlas_supported is False:
            return self._bruteforce_search(query_vec, app_name, top_k, framework)

        if _atlas_supported is True:
            return self._atlas_search(query_vec, app_name, top_k, framework)

        # Not yet probed — try Atlas
        try:
            results = self._atlas_search(query_vec, app_name, top_k, framework)
            with _atlas_lock:
                globals()["_atlas_supported"] = True
            return results
        except (OperationFailure, Exception) as exc:
            logger.info("Atlas $vectorSearch unavailable (%s), falling back to bruteforce.", exc)
            with _atlas_lock:
                globals()["_atlas_supported"] = False
            return self._bruteforce_search(query_vec, app_name, top_k, framework)

    def _atlas_search(
        self,
        query_vec: np.ndarray,
        app_name: Optional[str],
        top_k: int,
        framework: Optional[str],
    ) -> list[dict]:
        """
        Atlas $vectorSearch pipeline over the content vector field only.
        Requires a vector search index named VECTOR_INDEX_NAME on the vector field
        with numDimensions=384 (matching all-MiniLM-L6-v2).
        """
        pre_filter: dict = {}
        if app_name:
            pre_filter[F_APP_NAME] = {"$eq": app_name}
        if framework:
            pre_filter[F_FRAMEWORK] = {"$eq": framework}

        pipeline: list[dict] = [
            {
                "$vectorSearch": {
                    "index": VECTOR_INDEX_NAME,
                    "path": F_VECTOR,
                    "queryVector": query_vec.tolist(),
                    "numCandidates": max(50, top_k * 15),
                    "limit": top_k,
                    **({"filter": pre_filter} if pre_filter else {}),
                }
            },
            {
                "$project": {
                    F_APP_NAME: 1,
                    F_FILE_PATH: 1,
                    F_FRAMEWORK: 1,
                    F_COMMIT_SHA: 1,
                    F_LAST_UPDATED: 1,
                    F_CHUNK_INDEX: 1,
                    F_CHUNK_TEXT: 1,
                    F_QUESTIONS: 1,
                    F_CHUNK_SUMMARY: 1,
                    F_SUMMARY: 1,
                    F_FEATURE_FLAGS: 1,
                    F_JIRA_CONTEXT: 1,
                    F_GITHUB_CONTEXT: 1,
                    F_CONFLUENCE_CONTEXT: 1,
                    F_DATADOG_CONTEXT: 1,
                    F_NX_GRAPH_CONTEXT: 1,
                    "score": {"$meta": "vectorSearchScore"},
                }
            },
        ]

        docs = list(self._vectors.aggregate(pipeline))
        results = []
        for d in docs:
            results.append({
                F_FILE_PATH: d.get(F_FILE_PATH),
                F_APP_NAME: d.get(F_APP_NAME),
                F_FRAMEWORK: d.get(F_FRAMEWORK),
                F_COMMIT_SHA: d.get(F_COMMIT_SHA),
                F_LAST_UPDATED: _isoformat(d.get(F_LAST_UPDATED)),
                F_CHUNK_INDEX: d.get(F_CHUNK_INDEX),
                F_CHUNK_TEXT: d.get(F_CHUNK_TEXT),
                F_QUESTIONS: d.get(F_QUESTIONS) or [],
                F_CHUNK_SUMMARY: d.get(F_CHUNK_SUMMARY),
                F_SUMMARY: d.get(F_SUMMARY),
                F_FEATURE_FLAGS: d.get(F_FEATURE_FLAGS) or [],
                F_JIRA_CONTEXT: d.get(F_JIRA_CONTEXT),
                F_GITHUB_CONTEXT: d.get(F_GITHUB_CONTEXT),
                F_CONFLUENCE_CONTEXT: d.get(F_CONFLUENCE_CONTEXT),
                F_DATADOG_CONTEXT: d.get(F_DATADOG_CONTEXT),
                F_NX_GRAPH_CONTEXT: d.get(F_NX_GRAPH_CONTEXT),
            })
        return results

    def _bruteforce_search(
        self,
        query_vec: np.ndarray,
        app_name: Optional[str],
        top_k: int,
        framework: Optional[str],
    ) -> list[dict]:
        """
        Load docs into memory and rank with cosine similarity across
        content, question, and summary vectors (multi-vector scoring).
        """
        mongo_filter: dict = {}
        if app_name:
            mongo_filter[F_APP_NAME] = app_name
        if framework:
            mongo_filter[F_FRAMEWORK] = framework

        projection = {
            F_APP_NAME: 1,
            F_FILE_PATH: 1,
            F_FRAMEWORK: 1,
            F_COMMIT_SHA: 1,
            F_LAST_UPDATED: 1,
            F_VECTOR: 1,
            F_QUESTIONS_VECTORS: 1,
            F_SUMMARY_VECTOR: 1,
            F_CHUNK_INDEX: 1,
            F_CHUNK_TEXT: 1,
            F_QUESTIONS: 1,
            F_CHUNK_SUMMARY: 1,
            F_SUMMARY: 1,
            F_FEATURE_FLAGS: 1,
            F_JIRA_CONTEXT: 1,
            F_GITHUB_CONTEXT: 1,
            F_CONFLUENCE_CONTEXT: 1,
            F_DATADOG_CONTEXT: 1,
            F_NX_GRAPH_CONTEXT: 1,
        }

        docs = list(
            self._vectors
            .find(mongo_filter, projection)
            .sort(F_LAST_UPDATED, -1)
            .limit(BRUTEFORCE_SCAN_LIMIT)
        )

        if not docs:
            return []

        sims = self._score_docs(query_vec, docs)
        ranked = top_k_indices(sims, top_k)

        results = []
        for idx in ranked:
            d = docs[idx]
            results.append({
                F_FILE_PATH: d.get(F_FILE_PATH),
                F_APP_NAME: d.get(F_APP_NAME),
                F_FRAMEWORK: d.get(F_FRAMEWORK),
                F_COMMIT_SHA: d.get(F_COMMIT_SHA),
                F_LAST_UPDATED: _isoformat(d.get(F_LAST_UPDATED)),
                F_CHUNK_INDEX: d.get(F_CHUNK_INDEX),
                F_CHUNK_TEXT: d.get(F_CHUNK_TEXT),
                F_QUESTIONS: d.get(F_QUESTIONS) or [],
                F_CHUNK_SUMMARY: d.get(F_CHUNK_SUMMARY),
                F_SUMMARY: d.get(F_SUMMARY),
                F_FEATURE_FLAGS: d.get(F_FEATURE_FLAGS) or [],
                F_JIRA_CONTEXT: d.get(F_JIRA_CONTEXT),
                F_GITHUB_CONTEXT: d.get(F_GITHUB_CONTEXT),
                F_CONFLUENCE_CONTEXT: d.get(F_CONFLUENCE_CONTEXT),
                F_DATADOG_CONTEXT: d.get(F_DATADOG_CONTEXT),
                F_NX_GRAPH_CONTEXT: d.get(F_NX_GRAPH_CONTEXT),
            })
        return results

    # ------------------------------------------------------------------
    # Multi-vector scoring (bruteforce mode)
    # ------------------------------------------------------------------

    @staticmethod
    def _score_docs(query_vec: "np.ndarray", docs: list[dict]) -> "np.ndarray":
        """
        For each doc compute the best similarity across:
          1. content vector   (vector)
          2. question vectors (questions_vectors — max of per-question similarities)
          3. summary vector   (summary_vector)

        Final score = max(content_sim, best_question_sim, summary_sim).
        """
        n = len(docs)
        scores = np.full(n, -1.0, dtype=np.float32)

        # --- batch content vectors ---
        content_indices = [i for i, d in enumerate(docs) if d.get(F_VECTOR)]
        if content_indices:
            content_matrix = np.array(
                [docs[i][F_VECTOR] for i in content_indices], dtype=np.float32
            )
            content_sims = cosine_similarity(query_vec, content_matrix)
            for j, i in enumerate(content_indices):
                scores[i] = max(scores[i], float(content_sims[j]))

        # --- batch summary vectors ---
        summary_indices = [i for i, d in enumerate(docs) if d.get(F_SUMMARY_VECTOR)]
        if summary_indices:
            summary_matrix = np.array(
                [docs[i][F_SUMMARY_VECTOR] for i in summary_indices], dtype=np.float32
            )
            summary_sims = cosine_similarity(query_vec, summary_matrix)
            for j, i in enumerate(summary_indices):
                scores[i] = max(scores[i], float(summary_sims[j]))

        # --- per-doc question vectors (variable count) ---
        for i, d in enumerate(docs):
            q_vecs = d.get(F_QUESTIONS_VECTORS)
            if q_vecs:
                qm = np.array(q_vecs, dtype=np.float32)
                scores[i] = max(scores[i], float(cosine_similarity(query_vec, qm).max()))

        return scores

    # ------------------------------------------------------------------
    # get_app_context
    # ------------------------------------------------------------------

    def get_app_context(self, app_name: str) -> dict:
        """Aggregate all metadata stored across every document for an app."""
        docs = list(self._vectors.find(
            {F_APP_NAME: app_name},
            {F_VECTOR: 0, F_QUESTIONS_VECTORS: 0, F_SUMMARY_VECTOR: 0},
        ).sort(F_LAST_UPDATED, -1).limit(MAX_VECTORS_IN_MEMORY))

        if not docs:
            return {}

        github_items: list[dict] = []
        jira_items: list[dict] = []
        confluence_items: list[dict] = []
        datadog_items: list[dict] = []
        nx_items: list[dict] = []
        feature_flags: set[str] = set()
        frameworks: set[str] = set()
        commit_shas: set[str] = set()
        last_updated_max = None
        file_summaries: dict[str, dict] = {}

        for d in docs:
            if d.get(F_FRAMEWORK):
                frameworks.add(d[F_FRAMEWORK])
            if d.get(F_COMMIT_SHA):
                commit_shas.add(d[F_COMMIT_SHA])
            lu = d.get(F_LAST_UPDATED)
            if lu and (last_updated_max is None or lu > last_updated_max):
                last_updated_max = lu
            if d.get(F_GITHUB_CONTEXT):
                github_items.append(d[F_GITHUB_CONTEXT])
            if d.get(F_JIRA_CONTEXT):
                jira_items.append(d[F_JIRA_CONTEXT])
            if d.get(F_CONFLUENCE_CONTEXT):
                confluence_items.append(d[F_CONFLUENCE_CONTEXT])
            if d.get(F_FEATURE_FLAGS):
                feature_flags.update(d[F_FEATURE_FLAGS])
            if d.get(F_DATADOG_CONTEXT):
                datadog_items.append(d[F_DATADOG_CONTEXT])
            if d.get(F_NX_GRAPH_CONTEXT):
                nx_items.append(d[F_NX_GRAPH_CONTEXT])
            fp = d.get(F_FILE_PATH)
            if fp and fp not in file_summaries and (d.get(F_CHUNK_TEXT) or d.get(F_SUMMARY)):
                file_summaries[fp] = {
                    F_FILE_PATH: fp,
                    F_SUMMARY: d.get(F_SUMMARY),
                    F_CHUNK_SUMMARY: d.get(F_CHUNK_SUMMARY),
                    F_LAST_UPDATED: _isoformat(d.get(F_LAST_UPDATED)),
                }

        return {
            F_APP_NAME: app_name,
            R_FILE_COUNT: len(file_summaries),
            R_FRAMEWORKS: sorted(frameworks),
            R_COMMIT_SHAS: sorted(commit_shas),
            F_LAST_UPDATED: _isoformat(last_updated_max),
            R_FILE_SUMMARIES: list(file_summaries.values()),
            F_GITHUB_CONTEXT: _deduplicate_list(github_items),
            F_JIRA_CONTEXT: _deduplicate_list(jira_items),
            F_CONFLUENCE_CONTEXT: _deduplicate_list(confluence_items),
            F_FEATURE_FLAGS: sorted(feature_flags),
            F_DATADOG_CONTEXT: _deduplicate_list(datadog_items),
            F_NX_GRAPH_CONTEXT: _deduplicate_list(nx_items),
        }

    # ------------------------------------------------------------------
    # list_apps
    # ------------------------------------------------------------------

    def list_apps(self) -> list[dict]:
        """One summary record per distinct app_name, joined with whitelisted_repositories."""
        pipeline = [
            {
                "$group": {
                    "_id": f"${F_APP_NAME}",
                    F_LAST_UPDATED: {"$max": f"${F_LAST_UPDATED}"},
                    R_FRAMEWORKS: {"$addToSet": f"${F_FRAMEWORK}"},
                }
            },
            {"$sort": {"_id": 1}},
        ]
        app_stats = {r["_id"]: r for r in self._vectors.aggregate(pipeline)}

        whitelist = {
            w[F_APP_NAME]: w
            for w in self._whitelist.find(
                {},
                {F_APP_NAME: 1, F_PROJECT_TYPE: 1, F_TEAM: 1, F_REPO_LINK: 1},
            )
        }

        results = []
        for app_name, stats in app_stats.items():
            wl = whitelist.get(app_name, {})
            frameworks = sorted(f for f in stats.get(R_FRAMEWORKS, []) if f)
            results.append({
                F_APP_NAME: app_name,
                F_PROJECT_TYPE: wl.get(F_PROJECT_TYPE),
                F_TEAM: wl.get(F_TEAM),
                F_REPO_LINK: wl.get(F_REPO_LINK),
                F_LAST_UPDATED: _isoformat(stats.get(F_LAST_UPDATED)),
                R_FRAMEWORKS: frameworks,
            })
        return results

    def close(self) -> None:
        self._client.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _isoformat(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _deduplicate_list(items: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for item in items:
        key = json.dumps(item, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out
