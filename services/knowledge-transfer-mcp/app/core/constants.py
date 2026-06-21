# ---------------------------------------------------------------------------
# MongoDB document field names — document_vectors collection
# ---------------------------------------------------------------------------

F_APP_NAME = "app_name"
F_FILE_PATH = "file_path"
F_FRAMEWORK = "framework"
F_COMMIT_SHA = "commit_sha"
F_LAST_UPDATED = "last_updated"
F_ORIGIN_TYPE = "origin_type"

# Vector fields
F_VECTOR = "vector"
F_QUESTIONS_VECTORS = "questions_vectors"
F_SUMMARY_VECTOR = "summary_vector"

# Chunk fields
F_CHUNK_INDEX = "chunk_index"
F_CHUNK_TEXT = "chunk_text"
F_CHUNK_SUMMARY = "chunk_summary"
F_QUESTIONS = "questions"
F_SUMMARY = "summary"

# Context / metadata fields
F_FEATURE_FLAGS = "feature_flags"
F_GITHUB_CONTEXT = "github_context"
F_JIRA_CONTEXT = "jira_context"
F_CONFLUENCE_CONTEXT = "confluence_context"
F_DATADOG_CONTEXT = "datadog_context"
F_NX_GRAPH_CONTEXT = "nx_graph_context"

# ---------------------------------------------------------------------------
# MongoDB document field names — whitelisted_repositories collection
# ---------------------------------------------------------------------------

F_PROJECT_TYPE = "project_type"
F_TEAM = "team"
F_REPO_LINK = "repo_link"

# ---------------------------------------------------------------------------
# MongoDB document field names — handovers collection
# ---------------------------------------------------------------------------

F_NAMESPACE = "namespace"
F_KIND = "kind"
F_SESSION = "session"
F_AGENT_NAME = "agent"
F_TEXT = "text"
F_META = "meta"
F_EMBEDDING = "embedding"
F_TS = "ts"

# ---------------------------------------------------------------------------
# Response-only keys (not stored in Mongo, appear in MCP tool return values)
# ---------------------------------------------------------------------------

R_SIMILARITY_SCORE = "similarity_score"
R_VECTOR_COUNT = "vector_count"
R_FILE_COUNT = "file_count"
R_FILE_SUMMARIES = "file_summaries"
R_COMMIT_SHAS = "commit_shas"
R_FRAMEWORKS = "frameworks"
