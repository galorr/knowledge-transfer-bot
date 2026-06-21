import json
import logging
import time

import anthropic

from app.core.config import (
    ANTHROPIC_API_KEY_ENV,
    ANTHROPIC_BASE_URL,
    ANTHROPIC_MODEL,
    ENRICHER_API_RETRIES,
    ENRICHER_API_TIMEOUT_SECONDS,
    ENRICHER_MAX_TOKENS,
    ENRICHER_MAX_QUESTIONS,
)

logger = logging.getLogger(__name__)

_QUESTIONS_PROMPT = """\
Read the following code/documentation chunk and generate 3 to 5 questions that \
this chunk perfectly and completely answers. Focus on questions a developer would \
ask when searching a codebase knowledge base (e.g. "How does X work?", \
"Where is Y configured?", "What does Z return?").

Return ONLY a JSON array of question strings — no explanation, no markdown fences.

Chunk:
{chunk_text}"""

_SUMMARY_PROMPT = """\
Write a single plain-English sentence (≤ 25 words) that describes what the \
following code/documentation chunk does. Be precise and use concrete nouns. \
Return only the sentence, no punctuation beyond a period.

Chunk:
{chunk_text}"""

_RETRYABLE = (
    anthropic.RateLimitError,
    anthropic.APIConnectionError,
    anthropic.InternalServerError,
)


class ChunkEnricher:
    """
    Generates hypothetical questions and a one-sentence summary for each chunk
    using a small, fast LLM call. These are embedded alongside the raw chunk
    text to improve vector-search recall for question-phrased queries.
    """

    def __init__(self) -> None:
        self._client = anthropic.Anthropic(
            api_key=__import__("os").getenv(ANTHROPIC_API_KEY_ENV),
            base_url=ANTHROPIC_BASE_URL,
        )

    def enrich(self, chunk_text: str) -> dict:
        """
        Returns:
            {
                "questions": ["q1", "q2", ...],   # 3–5 strings
                "chunk_summary": "one sentence",  # 1 string
            }
        Falls back to empty lists / None on any error so ingestion is never blocked.
        """
        questions = self._generate_questions(chunk_text)
        chunk_summary = self._generate_summary(chunk_text)
        return {"questions": questions, "chunk_summary": chunk_summary}

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _call(self, prompt: str) -> str:
        for attempt in range(ENRICHER_API_RETRIES):
            try:
                msg = self._client.messages.create(
                    model=ANTHROPIC_MODEL,
                    max_tokens=ENRICHER_MAX_TOKENS,
                    timeout=ENRICHER_API_TIMEOUT_SECONDS,
                    messages=[{"role": "user", "content": prompt}],
                )
                return msg.content[0].text.strip()
            except _RETRYABLE as exc:
                if attempt == ENRICHER_API_RETRIES - 1:
                    raise
                time.sleep(2 ** (attempt + 1))
                logger.warning("ChunkEnricher retry %d: %s", attempt + 1, exc)
        return ""  # unreachable

    def _generate_questions(self, chunk_text: str) -> list[str]:
        try:
            raw = self._call(_QUESTIONS_PROMPT.replace("{chunk_text}", chunk_text))
            if not raw:
                return []
            # Strip markdown fences the model occasionally wraps around the JSON.
            raw = raw.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
                raw = raw.strip()
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(q) for q in parsed if q][:ENRICHER_MAX_QUESTIONS]
        except Exception as exc:
            logger.warning("ChunkEnricher: questions generation failed: %s", exc)
        return []

    def _generate_summary(self, chunk_text: str) -> str | None:
        try:
            return self._call(_SUMMARY_PROMPT.replace("{chunk_text}", chunk_text)) or None
        except Exception as exc:
            logger.warning("ChunkEnricher: summary generation failed: %s", exc)
        return None
