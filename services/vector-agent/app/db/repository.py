import hashlib
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

from bson import ObjectId
from pymongo import MongoClient, ReturnDocument
from pymongo.errors import OperationFailure
from sentence_transformers import SentenceTransformer

from app.core.config import (
    MONGO_URI,
    MONGO_DB_NAME,
    VECTORS_COLLECTION,
    WHITELIST_COLLECTION,
    AGENT_RUNS_COLLECTION,
    EMBEDDING_MODEL_NAME,
)
from app.core.constants import (
    F_APP_NAME,
    F_FILE_PATH,
    F_FRAMEWORK,
    F_COMMIT_SHA,
    F_LAST_UPDATED,
    F_ORIGIN_TYPE,
    F_REPO_TARGET_ROOT,
    F_CONTENT_HASH,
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
    F_METADATA,
    F_AGENT_RUN_ID,
    F_WHITELIST_REPO_ID,
    F_REPO_LINK,
    F_LAST_RUN_AT,
    F_STATUS,
    F_UPDATED_AT,
    F_ERRORS,
)
from app.core.schemas import (
    DOCUMENT_VECTORS_INDEXES,
    AGENT_RUNS_INDEXES,
    WHITELISTED_REPOSITORIES_INDEXES,
    DOCUMENT_VECTORS_SCHEMA,
    AGENT_RUNS_SCHEMA,
    WHITELISTED_REPOSITORIES_SCHEMA,
)
from app.core.enums import OriginType


class MongoRepository:
    def __init__(self):
        self._client = MongoClient(MONGO_URI)
        self._db = self._client[MONGO_DB_NAME]
        self._vectors = self._db[VECTORS_COLLECTION]
        self._whitelist = self._db[WHITELIST_COLLECTION]
        self._runs = self._db[AGENT_RUNS_COLLECTION]
        self._model = SentenceTransformer(EMBEDDING_MODEL_NAME)
        self._ensure_indexes()

    def _drop_stale_indexes(self) -> None:
        # app_file_unique was the pre-chunk index on (app_name, repo_target_root, file_path).
        # It must be dropped before the new app_file_chunk_unique index can be created.
        stale = {"app_file_unique"}
        try:
            existing = {idx["name"] for idx in self._vectors.list_indexes()}
            for name in stale & existing:
                self._vectors.drop_index(name)
        except OperationFailure as exc:
            if exc.code != 27:  # 27 = IndexNotFound, harmless if already gone
                raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("_drop_stale_indexes failed: %s", exc)

    def _ensure_indexes(self) -> None:
        self._drop_stale_indexes()
        for idx in DOCUMENT_VECTORS_INDEXES:
            self._vectors.create_index(idx["key"], name=idx["name"], unique=idx.get("unique", False))
        for idx in AGENT_RUNS_INDEXES:
            self._runs.create_index(idx["key"], name=idx["name"], unique=idx.get("unique", False))
        for idx in WHITELISTED_REPOSITORIES_INDEXES:
            self._whitelist.create_index(idx["key"], name=idx["name"], unique=idx.get("unique", False))
        for schema in (DOCUMENT_VECTORS_SCHEMA, AGENT_RUNS_SCHEMA, WHITELISTED_REPOSITORIES_SCHEMA):
            try:
                self._db.command(schema)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Whitelist
    # ------------------------------------------------------------------

    def get_whitelisted_repositories(self) -> list[dict]:
        return list(self._whitelist.find({}))

    def mark_repo_last_run(self, repo_link: str) -> None:
        self._whitelist.update_one(
            {F_REPO_LINK: repo_link},
            {"$set": {F_LAST_RUN_AT: datetime.now(timezone.utc)}},
        )

    # ------------------------------------------------------------------
    # Document vectors
    # ------------------------------------------------------------------

    def is_chunk_unchanged(
        self,
        app_name: str,
        repo_target_root: str,
        file_path: str,
        chunk_index: int,
        chunk_text: str,
    ) -> bool:
        """Return True if the stored content_hash matches the given chunk_text."""
        content_hash = hashlib.sha256(chunk_text.encode()).hexdigest()
        existing = self._vectors.find_one(
            {
                F_APP_NAME: app_name,
                F_REPO_TARGET_ROOT: repo_target_root,
                F_FILE_PATH: file_path,
                F_CHUNK_INDEX: chunk_index,
            },
            {F_CONTENT_HASH: 1},
        )
        return bool(existing and existing.get(F_CONTENT_HASH) == content_hash)

    def upsert_document_chunks(
        self,
        app_name: str,
        file_path: str,
        chunks: list[dict],
        commit_sha: str,
        repo_target_root: str = ".",
        framework: str | None = None,
        origin_type: OriginType = OriginType.GIT,
        agent_run_id: ObjectId | None = None,
        whitelist_repo_id: ObjectId | None = None,
        nx_graph_context: dict | None = None,
        github_context: dict | None = None,
        jira_context: dict | None = None,
        confluence_context: dict | None = None,
        feature_flags: list[str] | None = None,
        datadog_context: dict | None = None,
        summary: str | None = None,
        metadata: dict | None = None,
        assume_changed: bool = False,
    ) -> int:
        """Upsert one MongoDB document per chunk. Returns the number of chunks written.

        Set assume_changed=True when the caller has already verified all chunks are
        new or modified, skipping the internal content-hash find_one per chunk.
        """
        written = 0
        for chunk in chunks:
            chunk_index: int = chunk[F_CHUNK_INDEX]
            chunk_text: str = chunk[F_CHUNK_TEXT]
            if not chunk_text:
                continue

            content_hash = hashlib.sha256(chunk_text.encode()).hexdigest()
            if not assume_changed:
                existing = self._vectors.find_one(
                    {
                        F_APP_NAME: app_name,
                        F_REPO_TARGET_ROOT: repo_target_root,
                        F_FILE_PATH: file_path,
                        F_CHUNK_INDEX: chunk_index,
                    },
                    {F_CONTENT_HASH: 1},
                )
                if existing and existing.get(F_CONTENT_HASH) == content_hash:
                    continue

            # --- encode all strings for this chunk in a single forward pass ---
            questions: list[str] = chunk.get(F_QUESTIONS) or []
            chunk_summary: str | None = chunk.get(F_CHUNK_SUMMARY)
            non_empty_questions = [q for q in questions if q]
            texts = [chunk_text] + non_empty_questions + ([chunk_summary] if chunk_summary else [])
            vecs = self._model.encode(texts).tolist()
            content_vector = vecs[0]
            questions_vectors = vecs[1 : 1 + len(non_empty_questions)]
            summary_vector = vecs[-1] if chunk_summary else None

            doc = {
                F_APP_NAME: app_name,
                F_ORIGIN_TYPE: origin_type.value,
                F_REPO_TARGET_ROOT: repo_target_root,
                F_FILE_PATH: file_path,
                F_CHUNK_INDEX: chunk_index,
                F_CHUNK_TEXT: chunk_text,
                F_COMMIT_SHA: commit_sha,
                F_FRAMEWORK: framework,
                F_CONTENT_HASH: content_hash,
                F_SUMMARY: summary,
                F_VECTOR: content_vector,
                F_QUESTIONS: questions,
                F_QUESTIONS_VECTORS: questions_vectors,
                F_CHUNK_SUMMARY: chunk_summary,
                F_SUMMARY_VECTOR: summary_vector,
                F_LAST_UPDATED: datetime.now(timezone.utc),
            }

            if agent_run_id is not None:
                doc[F_AGENT_RUN_ID] = agent_run_id
            if whitelist_repo_id is not None:
                doc[F_WHITELIST_REPO_ID] = whitelist_repo_id
            if nx_graph_context is not None:
                doc[F_NX_GRAPH_CONTEXT] = nx_graph_context
            if github_context is not None:
                doc[F_GITHUB_CONTEXT] = github_context
            if jira_context is not None:
                doc[F_JIRA_CONTEXT] = jira_context
            if confluence_context is not None:
                doc[F_CONFLUENCE_CONTEXT] = confluence_context
            if feature_flags is not None:
                doc[F_FEATURE_FLAGS] = feature_flags
            if datadog_context is not None:
                doc[F_DATADOG_CONTEXT] = datadog_context
            if metadata is not None:
                doc[F_METADATA] = metadata

            self._vectors.update_one(
                {
                    F_APP_NAME: app_name,
                    F_REPO_TARGET_ROOT: repo_target_root,
                    F_FILE_PATH: file_path,
                    F_CHUNK_INDEX: chunk_index,
                },
                {"$set": doc},
                upsert=True,
            )
            written += 1
        return written

    # ------------------------------------------------------------------
    # Agent runs
    # ------------------------------------------------------------------

    def upsert_run_checkpoint(self, app_name: str, commit_sha: str, data: dict) -> ObjectId:
        data[F_UPDATED_AT] = datetime.now(timezone.utc)
        result = self._runs.find_one_and_update(
            {F_APP_NAME: app_name, F_COMMIT_SHA: commit_sha},
            {"$set": data, "$setOnInsert": {F_APP_NAME: app_name, F_COMMIT_SHA: commit_sha}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return result["_id"]

    def append_run_error(self, app_name: str, commit_sha: str, error: str) -> None:
        self._runs.update_one(
            {F_APP_NAME: app_name, F_COMMIT_SHA: commit_sha},
            {"$push": {F_ERRORS: error}, "$set": {F_UPDATED_AT: datetime.now(timezone.utc)}},
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        self._client.close()
