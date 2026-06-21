# knowledge-transfer-bot

A two-service system for semantic search over codebases. It clones Git repositories, analyzes their source code with Claude, generates vector embeddings, stores them in MongoDB, and exposes a FastMCP server for natural-language queries over that knowledge store.

---

## Table of Contents

- [Architecture](#architecture)
- [Quick Start](#quick-start)
- [Quick Start with Atlas Local](#quick-start-with-atlas-local)
- [Configuration](#configuration)
- [MCP Tools Reference](#mcp-tools-reference)
- [Vector Search Modes](#vector-search-modes)
- [How to Vectorize a Repository](#how-to-vectorize-a-repository)
- [Skills Overview](#skills-overview)
- [Scripts](#scripts)
- [Kubernetes Deployment](#kubernetes-deployment)
- [Contributing](#contributing)

---

## Architecture

```
                          ┌─────────────────────────────────────────────────┐
                          │                  MongoDB                        │
                          │                                                 │
                          │  document_vectors       whitelisted_repositories│
                          │  agent_runs             handovers               │
                          └───────────────┬──────────────────┬─────────────┘
                                          │  write           │  read
                   ┌──────────────────────┘                  └──────────────────────┐
                   │                                                                 │
        ┌──────────▼─────────────────┐                          ┌───────────────────▼──────────┐
        │        vector-agent        │                          │   knowledge-transfer-mcp     │
        │                            │                          │                              │
        │  1. Read whitelist         │                          │  FastMCP server (port 8765)  │
        │  2. Clone repo (shallow)   │                          │                              │
        │  3. Detect framework       │                          │  Tools:                      │
        │  4. Run Claude agent loop  │                          │   search_codebase            │
        │     (Bash/Read/Glob tools) │                          │   get_app_context            │
        │  5. Chunk source files     │                          │   list_apps                  │
        │  6. Embed (384-dim)        │                          │   save_handover              │
        │  7. Upsert to MongoDB      │                          │   get_handover               │
        │                            │                          │   list_handovers             │
        └────────────────────────────┘                          └──────────────────────────────┘
                    runs as                                                 │
                  CronJob / one-shot                            MCP clients connect here
                                                          (Claude Code, Claude Desktop, etc.)
```

**Embedding model:** all-MiniLM-L6-v2 (384 dimensions)
**LLM for analysis:** claude-opus-4-6
**Database:** MongoDB (community or Atlas)

---

## Quick Start

Requires Docker and Docker Compose.

```bash
# 1. Clone this repo
git clone https://github.com/my-org/knowledge-transfer-bot.git
cd knowledge-transfer-bot

# 2. Start MongoDB and the MCP server
docker compose up -d

# 3. Add a repository to the whitelist (replace values as needed)
mongosh "mongodb://user:password@localhost:27017/" --eval '
  db.getSiblingDB("knowledge_transfer_db").whitelisted_repositories.insertOne({
    app_name: "my-app",
    repo_link: "https://github.com/my-org/my-repo",
    project_type: "backend",
    team: "platform"
  })
'

# 4. Run the vector-agent to index the repository
docker build --target vector-agent -t vector-agent .
docker run --rm \
  --network host \
  -e ANTHROPIC_API_KEY=sk-ant-... \
  -e MONGO_URI="mongodb://user:password@localhost:27017/" \
  vector-agent
```

The MCP server is now available at `http://localhost:8765`.

### Connecting to Claude Code

Add the following to your Claude Code MCP configuration:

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

## Quick Start with Atlas Local

MongoDB Atlas Local enables the `$vectorSearch` aggregation stage locally, which provides ANN (approximate nearest neighbour) search instead of in-memory cosine scanning.

```bash
# Start with the Atlas Local override
docker compose -f docker-compose.yml -f docker-compose.atlas.yml up -d
```

The Atlas Local image includes `mongot` (the vector search engine). The init script at `atlas-init/01-bootstrap.js` creates the `vector_index` on `document_vectors.vector` automatically on startup.

When using this compose override, `VECTOR_SEARCH_MODE` is set to `atlas` automatically. The index uses 384 dimensions (cosine similarity), matching all-MiniLM-L6-v2.

---

## Configuration

### vector-agent

| Variable | Default | Description |
|---|---|---|
| `MONGO_URI` | `mongodb://localhost:27017/` | MongoDB connection string |
| `MONGO_DB_NAME` | `knowledge_transfer_db` | Database name |
| `ANTHROPIC_API_KEY` | (required) | Anthropic API key |
| `ANTHROPIC_MODEL` | `claude-opus-4-6` | Claude model for analysis |
| `ANTHROPIC_BASE_URL` | `https://api.anthropic.com` | Anthropic API base URL |
| `GIT_TOKEN` | (required for private repos) | OAuth2 token injected into HTTPS clone URLs |
| `AGENT_TIMEOUT_SECONDS` | `1800` | Wall-clock timeout per repository (30 min) |
| `AGENT_MAX_TURNS` | `100` | Maximum agent turns per repository |
| `AGENT_MAX_VECTORS` | `2000` | Maximum vectors inserted per repository before capping |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | sentence-transformers model name |
| `EMBEDDING_DIMS` | `384` | Embedding dimensions (must match the model and Atlas index) |

### knowledge-transfer-mcp

| Variable | Default | Description |
|---|---|---|
| `MONGO_URI` | `mongodb://user:password@127.0.0.1:27017/` | MongoDB connection string |
| `MONGO_DB_NAME` | `knowledge_transfer_db` | Database name |
| `ANTHROPIC_API_KEY` | (required) | Anthropic API key |
| `VECTOR_SEARCH_MODE` | `auto` | `bruteforce` \| `atlas` \| `auto` |
| `VECTOR_INDEX_NAME` | `vector_index` | Name of the Atlas vector search index |
| `BRUTEFORCE_SCAN_LIMIT` | `5000` | Max documents loaded into memory in bruteforce mode |
| `MAX_VECTORS_IN_MEMORY` | `5000` | Safety cap on documents loaded per `get_app_context` call |
| `MAX_TOP_K` | `50` | Hard ceiling on `top_k` for `search_codebase` |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | sentence-transformers model name (must match vector-agent) |

---

## MCP Tools Reference

The `knowledge-transfer-mcp` server exposes six tools.

| Tool | Arguments | Description |
|---|---|---|
| `search_codebase` | `query`, `app_name?`, `top_k?`, `framework?` | Semantic search over stored vectors. Returns ranked file chunks. |
| `get_app_context` | `app_name` | Aggregate all metadata for one application: frameworks, commit SHAs, file summaries, and any linked context. |
| `list_apps` | (none) | List all vectorized applications with metadata. |
| `save_handover` | `text`, `namespace`, `session`, `agent?`, `meta?` | Persist a structured session handover note so a fresh session can resume with full context. |
| `get_handover` | `namespace`, `session?` | Retrieve the most recent handover for a namespace. |
| `list_handovers` | `namespace` | List all handovers for a namespace, newest first, with 200-character previews. |

### search_codebase

```
search_codebase(
  query="authentication middleware",
  app_name="my-app",    # optional — restricts to one app
  top_k=10,             # default 10, max 50
  framework="NestJS"    # optional filter
)
```

Returns a ranked list of chunk dicts including `file_path`, `chunk_text`, `chunk_summary`, `questions`, `commit_sha`, `last_updated`, and any attached context fields.

### get_app_context

```
get_app_context(app_name="my-app")
```

Returns aggregated metadata: `frameworks`, `commit_shas`, `last_updated`, `file_summaries` (one per file), plus any `github_context`, `jira_context`, `confluence_context`, `feature_flags`, `datadog_context`, and `nx_graph_context` collected during vectorization.

### save_handover / get_handover / list_handovers

The handover tools let an agent persist its working context at the end of a session and retrieve it at the start of the next one, without replaying full chat history.

**Recommended handover format:**

```markdown
## State
Current branch, what is done, what is verified.

## Key Files
- path/to/file.ts — why it matters

## Decisions
Choices made and their rationale.

## Next Steps
1. Ordered, concrete next actions.

## Open Questions
Anything ambiguous or needing human input.
```

---

## Vector Search Modes

The MCP service supports three search modes, controlled by `VECTOR_SEARCH_MODE`.

| Mode | Behaviour | When to use |
|---|---|---|
| `auto` | Tries Atlas `$vectorSearch` on startup. Falls back to bruteforce if Atlas is unavailable. | Default — works with both plain MongoDB and Atlas. |
| `atlas` | Always uses `$vectorSearch` ANN pipeline. Fails if the index is absent. | When running Atlas Local or MongoDB Atlas. Faster at scale. |
| `bruteforce` | Loads vectors into memory and ranks with cosine similarity. Supports multi-vector scoring (content + questions + summary). | Plain `mongo:7` without a vector search index. |

**Multi-vector scoring** (bruteforce only): each chunk stores three vector types — the content embedding, per-question embeddings, and a summary embedding. The final relevance score is the maximum cosine similarity across all three, which improves recall for queries that match a generated question or summary rather than the raw chunk text.

The Atlas mode scores against the content vector only (as the `$vectorSearch` stage does not support multi-field max scoring in a single pipeline pass).

---

## How to Vectorize a Repository

1. **Add the repository to the whitelist** in MongoDB:

```javascript
db.getSiblingDB("knowledge_transfer_db").whitelisted_repositories.insertOne({
  app_name: "my-app",          // used as the search key in MCP tools
  repo_link: "https://github.com/my-org/my-repo",
  project_type: "backend",     // optional — returned by list_apps
  team: "platform",            // optional — returned by list_apps
  project_path: "apps/my-app", // optional — for monorepo sub-roots
  jira_project_key: "MYAPP",   // optional — enriches context
  confluence_space_key: "~MYAPP" // optional — enriches context
})
```

2. **Run the vector-agent.** It reads all documents from `whitelisted_repositories`, clones each repo, runs the Claude analysis loop, and upserts vector chunks into `document_vectors`.

```bash
# One-shot via Docker
docker run --rm \
  -e ANTHROPIC_API_KEY=sk-ant-... \
  -e MONGO_URI="mongodb://user:password@mongo-host:27017/" \
  ghcr.io/my-org/knowledge-transfer-bot/vector-agent:latest
```

3. **Monitor progress** by querying the `agent_runs` collection:

```javascript
db.agent_runs.find({ app_name: "my-app" }).sort({ started_at: -1 }).limit(5)
```

Status values: `running`, `completed`, `failed`, `capped`.

Cap reasons: `timeout`, `max_turns`, `max_vectors`.

---

## Skills Overview

Skills are SKILL.md prompt files that can be loaded by Claude Code sessions or by the vector-agent itself.

| Skill | Location | Purpose |
|---|---|---|
| `knowledge-transfer` | `skills/knowledge-transfer/` | Full codebase vectorization — the primary prompt loaded by the vector-agent in Docker |
| `kt-vectorize` | `skills/kt-vectorize/` | Inline vectorization for interactive Claude Code sessions |
| `ask-codebase` | `skills/ask-codebase/` | Natural-language Q&A over indexed repositories using the MCP tools |
| `pr-desc` | `skills/pr-desc/` | Structured PR description generation using codebase context |
| `nx-graph` | `skills/nx-graph/` | Nx monorepo dependency analysis — generates `nx_graph_context` attached to vectors |

---

## Scripts

The `scripts/` directory contains CLI utilities for working with the vector store directly.

### scripts/codebase_qa.py

Interactive Q&A over indexed repositories. Connects to MongoDB, embeds your query, and returns the top matching chunks.

```bash
cd scripts
pip install pymongo sentence-transformers python-dotenv
python codebase_qa.py --app my-app --query "how does authentication work"
```

### scripts/pr_desc.py

Generates a structured pull request description by searching the vector store for context relevant to changed files.

```bash
python pr_desc.py --app my-app --diff-file changes.diff
```

Both scripts read `MONGO_URI` and `MONGO_DB_NAME` from the environment (or a `.env` file in the project root).

---

## Kubernetes Deployment

Reference Kubernetes manifests are provided in `k8s/`:

- `k8s/vector-agent-cronjob.yaml` — CronJob that runs vector-agent on a schedule
- `k8s/mcp-deployment.yaml` — Deployment and Service for knowledge-transfer-mcp
- `k8s/README.md` — Deployment instructions and configuration notes

See `k8s/README.md` for full deployment guidance.

---

## Contributing

1. Fork the repository and create a feature branch.
2. The project uses [uv](https://docs.astral.sh/uv/) for dependency management. Install dependencies with `uv sync` from the repo root (workspace mode).
3. Services live under `services/`. Each service has its own `pyproject.toml`.
4. The CI/CD pipeline (`.github/workflows/ci-cd.yaml`) builds and publishes Docker images to GHCR on pushes to `main` that change service files.
5. Open a pull request with a clear description of what changed and why.
