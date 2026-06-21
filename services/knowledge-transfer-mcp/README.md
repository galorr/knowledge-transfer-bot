# knowledge-transfer-mcp

The read-side service of knowledge-transfer-bot. A [FastMCP](https://github.com/jlowin/fastmcp) server that exposes six tools for semantic search over the MongoDB vector store and for persisting and retrieving session context handovers.

Default port: **8765**

---

## What It Does

```
MCP client (Claude Code / Claude Desktop / any MCP-compatible agent)
         │
         │  HTTP/SSE (MCP protocol)
         ▼
  knowledge-transfer-mcp  (FastMCP, port 8765)
         │
         │  sentence-transformers (all-MiniLM-L6-v2) encodes queries
         ▼
  MongoDB
    document_vectors  ← vector search (Atlas or bruteforce cosine)
    handovers         ← read/write for session context handovers
    whitelisted_repositories ← metadata for list_apps
```

The service is read-only with respect to `document_vectors`. Writing to the vector store is done exclusively by `vector-agent`.

---

## Running Locally

### Via Docker Compose (recommended)

```bash
# From the repo root — starts MongoDB and the MCP server together
docker compose up -d
```

The MCP server listens at `http://localhost:8765`.

### Directly with uv

```bash
cd services/knowledge-transfer-mcp
uv sync

export MONGO_URI="mongodb://user:password@localhost:27017/"
export ANTHROPIC_API_KEY=sk-ant-...

uv run python server.py --transport http --port 8765
```

---

## Connecting from Claude Desktop

Add the following to your Claude Desktop configuration file (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "knowledge-transfer": {
      "url": "http://localhost:8765/mcp/"
    }
  }
}
```

On macOS the config file is typically at:
`~/Library/Application Support/Claude/claude_desktop_config.json`

After saving, restart Claude Desktop. The six knowledge-transfer tools will appear in the tool list.

### Connecting from Claude Code

Add the MCP server to your project's `.mcp.json` or to your user-level Claude Code settings:

```json
{
  "mcpServers": {
    "knowledge-transfer": {
      "url": "http://localhost:8765/mcp/"
    }
  }
}
```

---

## MCP Tools Reference

### search_codebase

Search repositories by natural-language description. Returns ranked file chunks.

**Arguments:**

| Argument | Type | Required | Description |
|---|---|---|---|
| `query` | string | yes | Natural-language description of what you are looking for |
| `app_name` | string | no | Restrict results to one application (strongly recommended) |
| `top_k` | int | no | Number of results (default `10`, max `50`) |
| `framework` | string | no | Filter by framework (e.g. `Angular`, `NestJS`, `Python`) |

**Returns:** List of chunk dicts, each with:
- `file_path` — relative path within the repository
- `app_name` — application identifier
- `framework` — detected framework
- `commit_sha` — commit the chunk was vectorized from
- `last_updated` — ISO 8601 timestamp
- `chunk_index` — zero-based position within the file
- `chunk_text` — the raw chunk content
- `questions` — generated retrieval questions for the chunk
- `chunk_summary` — one-sentence summary of the chunk
- `summary` — full-file summary
- `feature_flags` — feature flag names referenced in the file (if any)
- `github_context`, `jira_context`, `confluence_context`, `datadog_context`, `nx_graph_context` — enrichment metadata attached during vectorization

**Example:**

```
search_codebase(
  query="how does JWT token refresh work",
  app_name="my-app",
  top_k=5
)
```

---

### get_app_context

Retrieve aggregated metadata for one application. Useful for getting a high-level picture before drilling into specific files.

**Arguments:**

| Argument | Type | Required | Description |
|---|---|---|---|
| `app_name` | string | yes | Exact application name (e.g. `my-app`) |

**Returns:** Dict with:
- `app_name`
- `file_count` — total number of distinct files vectorized
- `frameworks` — sorted list of detected frameworks
- `commit_shas` — set of commit SHAs in the store for this app
- `last_updated` — most recent vector timestamp
- `file_summaries` — list of `{file_path, summary, chunk_summary, last_updated}` per file
- `github_context`, `jira_context`, `confluence_context`, `feature_flags`, `datadog_context`, `nx_graph_context` — deduplicated lists of all context attached to this app's vectors

Returns an empty dict if the app is not found.

---

### list_apps

List all vectorized applications.

**Arguments:** (none)

**Returns:** List of dicts, one per application:
- `app_name`
- `project_type` — from the whitelist document (e.g. `backend`, `frontend`)
- `team` — from the whitelist document
- `repo_link` — source repository URL
- `last_updated` — most recent vector timestamp
- `frameworks` — sorted list of detected frameworks

---

### save_handover

Persist a structured context handover note. Use this at the end of a session so that a fresh session (or a different agent) can resume with full context.

**Arguments:**

| Argument | Type | Required | Description |
|---|---|---|---|
| `text` | string | yes | Full handover markdown (keep under ~400 words) |
| `namespace` | string | yes | Repo or project name used as the retrieval scope (e.g. `my-app`) |
| `session` | string | yes | Session identifier grouping related handovers (e.g. `auth-refactor`) |
| `agent` | string | no | Name of the agent writing the handover (default: `claude`) |
| `meta` | dict | no | Optional arbitrary metadata (e.g. `{"ticket": "PROJ-123"}`) |

**Returns:** The stored document's ID string.

**Recommended handover structure:**

```markdown
## State
Current branch, what is done, what is verified.

## Key Files
- src/auth/token.service.ts — JWT refresh logic lives here
- src/auth/auth.module.ts — module wiring

## Decisions
- Chose stateless JWT over session cookies for horizontal scaling.

## Next Steps
1. Add refresh token rotation.
2. Write unit tests for expiry edge cases.

## Open Questions
- Should refresh tokens be stored in Redis or MongoDB?
```

---

### get_handover

Retrieve the most recent handover for a namespace.

**Arguments:**

| Argument | Type | Required | Description |
|---|---|---|---|
| `namespace` | string | yes | Repo or project name |
| `session` | string | no | Filter to a specific session. If omitted, returns the latest across all sessions. |

**Returns:** Dict with `text`, `session`, `agent`, `ts` (ISO 8601), `meta` — or an empty dict if no handover exists.

---

### list_handovers

List all handovers for a namespace, newest first.

**Arguments:**

| Argument | Type | Required | Description |
|---|---|---|---|
| `namespace` | string | yes | Repo or project name |

**Returns:** List of dicts with `session`, `agent`, `ts`, and `preview` (first 200 characters of text). Returns up to 20 entries.

---

## Vector Search Modes

Controlled by the `VECTOR_SEARCH_MODE` environment variable.

### auto (default)

The service probes Atlas `$vectorSearch` on the first query. If the operation succeeds, all subsequent queries use Atlas. If it fails (e.g. running against plain `mongo:7`), the service permanently switches to bruteforce for the lifetime of the process.

This is the safest default: it works with both community MongoDB and Atlas without any configuration change.

### atlas

Always uses the MongoDB `$vectorSearch` aggregation stage. Requires either:
- **MongoDB Atlas** (cloud) with a vector search index configured
- **MongoDB Atlas Local** (via `docker-compose.atlas.yml`) with the bootstrap index created by `atlas-init/01-bootstrap.js`

The index must be named `vector_index` (or override with `VECTOR_INDEX_NAME`) and must be defined with `numDimensions: 384` and `similarity: cosine`.

Atlas mode is faster at scale because it uses approximate nearest-neighbour search without loading all vectors into memory.

### bruteforce

Loads up to `BRUTEFORCE_SCAN_LIMIT` vectors (default 5000) into memory and ranks them with cosine similarity. Works with any MongoDB installation.

**Multi-vector scoring:** In bruteforce mode, each chunk is scored against three embedding types — the content vector, per-question vectors, and the summary vector. The final score is the maximum across all three. This means a query that matches a generated question or a file summary (but not the raw chunk text) will still surface the relevant chunk. Atlas mode does not support this because `$vectorSearch` operates on a single field.

---

## Configuration

| Variable | Default | Description |
|---|---|---|
| `MONGO_URI` | `mongodb://user:password@127.0.0.1:27017/` | MongoDB connection string |
| `MONGO_DB_NAME` | `knowledge_transfer_db` | Database name |
| `ANTHROPIC_API_KEY` | (required) | Anthropic API key |
| `VECTOR_SEARCH_MODE` | `auto` | `bruteforce` \| `atlas` \| `auto` |
| `VECTOR_INDEX_NAME` | `vector_index` | Atlas vector search index name on `document_vectors.vector` |
| `BRUTEFORCE_SCAN_LIMIT` | `5000` | Max documents scanned per bruteforce query |
| `MAX_VECTORS_IN_MEMORY` | `5000` | Max documents loaded per `get_app_context` call |
| `MAX_TOP_K` | `50` | Hard ceiling on `top_k` for `search_codebase` |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | sentence-transformers model (must match vector-agent) |

---

## MongoDB Collections

| Collection | Written by | Read by |
|---|---|---|
| `document_vectors` | vector-agent | knowledge-transfer-mcp |
| `whitelisted_repositories` | user / operator | vector-agent, knowledge-transfer-mcp (list_apps) |
| `agent_runs` | vector-agent | user / operator (monitoring) |
| `handovers` | knowledge-transfer-mcp (save_handover) | knowledge-transfer-mcp (get_handover, list_handovers) |

---

## Key Source Files

| File | Purpose |
|---|---|
| `server.py` | FastMCP app definition — all six tools |
| `app/db/repository.py` | `VectorSearchRepository` — Atlas and bruteforce search, `get_app_context`, `list_apps` |
| `app/db/similarity.py` | Pure-NumPy cosine similarity and top-k ranking utilities |
| `app/handover/repository.py` | `HandoverRepository` — save/get/list handover notes in MongoDB |
| `app/core/config.py` | All environment variable bindings and defaults |
| `app/core/constants.py` | MongoDB field name constants |
