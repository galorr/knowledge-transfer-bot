import os

from dotenv import load_dotenv

load_dotenv()

MONGO_URI: str = os.getenv("MONGO_URI", "mongodb://user:password@127.0.0.1:27017/")
MONGO_DB_NAME: str = os.getenv("MONGO_DB_NAME", "knowledge_transfer_db")
VECTORS_COLLECTION: str = "document_vectors"
WHITELIST_COLLECTION: str = "whitelisted_repositories"
HANDOVERS_COLLECTION: str = "handovers"

EMBEDDING_MODEL_NAME: str = os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")

# Safety valve: max documents loaded into memory for client-side cosine search.
# When no app_name filter is provided the collection can be large; we cap it
# and prefer the most recently updated documents.
MAX_VECTORS_IN_MEMORY: int = int(os.getenv("MAX_VECTORS_IN_MEMORY", "5000"))

# Hard ceiling on top_k to keep tool responses lean.
MAX_TOP_K: int = int(os.getenv("MAX_TOP_K", "50"))

# Vector search mode: "atlas" | "bruteforce" | "auto"
# "auto"       — try Atlas $vectorSearch first; fall back to brute-force cosine on failure.
# "atlas"      — always use Atlas $vectorSearch (requires mongodb-atlas-local or Atlas).
# "bruteforce" — always use in-memory cosine similarity (works on any MongoDB).
VECTOR_SEARCH_MODE: str = os.getenv("VECTOR_SEARCH_MODE", "auto")

# Max documents scanned in brute-force mode.
BRUTEFORCE_SCAN_LIMIT: int = int(os.getenv("BRUTEFORCE_SCAN_LIMIT", "5000"))

# Name of the Atlas vector search index on document_vectors.vector.
VECTOR_INDEX_NAME: str = os.getenv("VECTOR_INDEX_NAME", "vector_index")
