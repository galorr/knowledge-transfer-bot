import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

MONGO_URI: str = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
MONGO_DB_NAME: str = os.getenv("MONGO_DB_NAME", "knowledge_transfer_db")
VECTORS_COLLECTION: str = "document_vectors"
WHITELIST_COLLECTION: str = "whitelisted_repositories"
AGENT_RUNS_COLLECTION: str = "agent_runs"

EMBEDDING_MODEL_NAME: str = os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
ANTHROPIC_MODEL: str = os.getenv("ANTHROPIC_MODEL", "claude-opus-4-6")

ANTHROPIC_API_KEY_ENV: str = "ANTHROPIC_API_KEY"
ANTHROPIC_BASE_URL_ENV: str = "ANTHROPIC_BASE_URL"
ANTHROPIC_BASE_URL: str = os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
GIT_TOKEN_ENV: str = "GIT_TOKEN"
GIT_TERMINAL_PROMPT_ENV: str = "GIT_TERMINAL_PROMPT"
GIT_ASKPASS_ENV: str = "GIT_ASKPASS"

# kt-vectorize env var names and defaults
KT_DIR_ENV: str = "KT_DIR"
KT_OUT_DIR_ENV: str = "KT_OUT_DIR"
KT_SKILL_MD_ENV: str = "KT_SKILL_MD"
KT_OUT_DIR_DEFAULT: str = "/tmp/kt-out"

# Agent run limits — all overridable via environment variables
AGENT_TIMEOUT_SECONDS: int = int(os.getenv("AGENT_TIMEOUT_SECONDS", "1800"))  # 30 min per repo
AGENT_MAX_TURNS: int = int(os.getenv("AGENT_MAX_TURNS", "100"))
AGENT_MAX_VECTORS: int = int(os.getenv("AGENT_MAX_VECTORS", "2000"))
AGENT_API_RETRIES: int = int(os.getenv("AGENT_API_RETRIES", "3"))
CLONE_TIMEOUT_SECONDS: int = int(os.getenv("CLONE_TIMEOUT_SECONDS", "120"))

# Timeouts for individual tool calls and external requests
BASH_TIMEOUT_SECONDS: int = int(os.getenv("BASH_TIMEOUT_SECONDS", "60"))
GIT_LS_FILES_TIMEOUT_SECONDS: int = 30
ENRICHER_API_TIMEOUT_SECONDS: float = 60.0
ENRICHER_API_RETRIES: int = 3

# LLM generation limits
AGENT_MAX_TOKENS: int = 64000
ENRICHER_MAX_TOKENS: int = 512
ENRICHER_MAX_QUESTIONS: int = 5

# Checkpoint frequency — write a run checkpoint every N vectors inserted
CHECKPOINT_INTERVAL_VECTORS: int = 50

# Git clone depth for shallow clones
GIT_CLONE_DEPTH: int = 1

# Number of hex characters to show in short commit SHA log messages
COMMIT_SHA_SHORT_LENGTH: int = 8

# Semantic chunking — target window and hard ceiling in approximate tokens.
# 1 token ≈ 4 characters; these translate to ~200 and ~500 tokens respectively.
CHUNK_TARGET_CHARS: int = 800
CHUNK_MAX_CHARS: int = 2000

# Files larger than this are skipped by PrepareFile to avoid flooding the context.
MAX_FILE_CHARS: int = 200_000

# In Docker, SKILL_MD_PATH defaults to /app/skill.md (copied by the Dockerfile).
# In the monorepo checkout, override with the env var or let it default to the root-relative path.
SKILL_MD_PATH: Path = Path(os.getenv(
    "SKILL_MD_PATH",
    str(Path(__file__).resolve().parents[4] / "skills" / "kt-vectorize" / "SKILL.md"),
))


def load_skill_prompt() -> str:
    return SKILL_MD_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Tool output caps — applied in agent tool handlers to prevent context flood.
# These match the caps used in standalone scripts (scripts/codebase_qa.py, etc.)
# ---------------------------------------------------------------------------

MAX_GREP_MATCHES: int = int(os.getenv("MAX_GREP_MATCHES", "200"))
MAX_GLOB_MATCHES: int = int(os.getenv("MAX_GLOB_MATCHES", "500"))
MAX_FILE_READ_BYTES: int = int(os.getenv("MAX_FILE_READ_BYTES", "200000"))
MAX_TOOL_OUTPUT_CHARS: int = int(os.getenv("MAX_TOOL_OUTPUT_CHARS", "12000"))

# Embedding dimensions for the default model (all-MiniLM-L6-v2).
# Must match the Atlas vector search index numDimensions if using Atlas $vectorSearch.
EMBEDDING_DIMS: int = int(os.getenv("EMBEDDING_DIMS", "384"))
