"""
HandoverRepository — store and retrieve structured context handover notes.

A handover is a markdown document with sections:
  ## State / ## Key Files / ## Decisions / ## Next Steps / ## Open Questions

Handovers are stored in the `handovers` MongoDB collection (separate from
document_vectors) and embedded for optional semantic recall. They are a
lightweight way to resume long sessions without replaying full chat history.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Optional

from pymongo import MongoClient, DESCENDING

from app.core.config import (
    MONGO_URI,
    MONGO_DB_NAME,
    HANDOVERS_COLLECTION,
    EMBEDDING_MODEL_NAME,
)
from app.core.constants import (
    F_NAMESPACE,
    F_KIND,
    F_SESSION,
    F_AGENT_NAME,
    F_TEXT,
    F_META,
    F_EMBEDDING,
    F_TS,
)


class HandoverRepository:
    """Persist and retrieve session handover notes in MongoDB."""

    def __init__(self) -> None:
        self._client = MongoClient(MONGO_URI)
        self._db = self._client[MONGO_DB_NAME]
        self._col = self._db[HANDOVERS_COLLECTION]
        self._model = None
        self._model_lock = threading.Lock()
        self._ensure_indexes()

    def _ensure_indexes(self) -> None:
        self._col.create_index([(F_NAMESPACE, 1), (F_TS, DESCENDING)], name="namespace_ts")
        self._col.create_index([(F_NAMESPACE, 1), (F_SESSION, 1)], name="namespace_session")

    def _get_model(self):
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer
                    self._model = SentenceTransformer(EMBEDDING_MODEL_NAME)
        return self._model

    def save_handover(
        self,
        text: str,
        namespace: str,
        session: str,
        agent: str = "claude",
        meta: Optional[dict] = None,
    ) -> str:
        """
        Persist a handover note to MongoDB.

        Args:
            text:      The full handover markdown (State/Key Files/Decisions/…).
            namespace: Repo or project name used to scope retrieval.
            session:   Session identifier (e.g. 'oauth-fix', 'default').
            agent:     Name of the agent that produced this handover.
            meta:      Optional arbitrary metadata dict.

        Returns:
            The inserted document's string _id.
        """
        embedding = self._get_model().encode(text).tolist()
        doc = {
            F_NAMESPACE: namespace,
            F_KIND: "handover",
            F_SESSION: session,
            F_AGENT_NAME: agent,
            F_TEXT: text,
            F_EMBEDDING: embedding,
            F_TS: datetime.now(timezone.utc),
        }
        if meta:
            doc[F_META] = meta
        result = self._col.insert_one(doc)
        return str(result.inserted_id)

    def get_latest_handover(
        self,
        namespace: str,
        session: Optional[str] = None,
    ) -> Optional[dict]:
        """
        Retrieve the most recent handover for a namespace (and optionally a session).

        Returns a dict with text, session, agent, ts, meta — or None if not found.
        """
        query: dict = {F_NAMESPACE: namespace, F_KIND: "handover"}
        if session:
            query[F_SESSION] = session

        doc = self._col.find_one(
            query,
            {F_EMBEDDING: 0},  # exclude embedding from return value
            sort=[(F_TS, DESCENDING)],
        )
        if not doc:
            return None
        return {
            "text": doc.get(F_TEXT),
            "session": doc.get(F_SESSION),
            "agent": doc.get(F_AGENT_NAME),
            "ts": doc[F_TS].isoformat() if doc.get(F_TS) else None,
            "meta": doc.get(F_META),
        }

    def list_handovers(self, namespace: str) -> list[dict]:
        """
        List all handover summaries for a namespace (newest first).
        Returns truncated text previews for browsing.
        """
        docs = list(
            self._col.find(
                {F_NAMESPACE: namespace, F_KIND: "handover"},
                {F_EMBEDDING: 0},
                sort=[(F_TS, DESCENDING)],
            ).limit(20)
        )
        return [
            {
                "session": d.get(F_SESSION),
                "agent": d.get(F_AGENT_NAME),
                "ts": d[F_TS].isoformat() if d.get(F_TS) else None,
                "preview": (d.get(F_TEXT) or "")[:200],
            }
            for d in docs
        ]

    def close(self) -> None:
        self._client.close()
