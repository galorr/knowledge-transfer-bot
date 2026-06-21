# vector-agent

The write-side service of knowledge-transfer-bot. It reads a whitelist of Git repositories from MongoDB, clones each one, runs a Claude agent loop to analyze source code, generates 384-dimensional embeddings with all-MiniLM-L6-v2, and upserts the results into the `document_vectors` MongoDB collection.

---

## What It Does

```
whitelisted_repositories
         │
         │  1. fetch repos
         ▼
  [for each repo]
         │
         │  2. shallow clone (depth=1)
         ▼
  detect framework
  (Angular / NestJS / Next.js / Python / Java / …)
         │
         │  3. run Claude agent loop
         │     tools: Bash, Read, Glob
         │     model: claude-opus-4-6
         ▼
  source files → semantic chunks (≈200–500 tokens each)
         │
         │  4. encode with all-MiniLM-L6-v2 (384 dims)
         │     vectors: content, per-question, summary
         ▼
  document_vectors (MongoDB)
  agent_runs       (MongoDB — progress + status)
```

Each file is split into semantic chunks. For every chunk the agent stores:
- The chunk text
- A content embedding
- Up to five generated question embeddings (improves retrieval recall)
- A summary embedding

Chunks are upserted (not duplicated) using a content hash, so re-running against an unchanged file is a no-op.

---

## Running Locally

### Prerequisites

- Python 3.9+
- [uv](https://docs.astral.sh/uv/)
- A running MongoDB instance (see root `docker-compose.yml`)
- An Anthropic API key

### Steps

```bash
# 1. Start MongoDB
docker compose -f ../../docker-compose.yml up -d mongodb

# 2. Install dependencies
cd services/vector-agent
uv sync

# 3. Set required environment variables
export ANTHROPIC_API_KEY=sk-ant-...
export MONGO_URI="mongodb://user:password@localhost:27017/"

# 4. Add at least one repository to the whitelist (see below)

# 5. Run
uv run python main.py
```

The agent exits when all whitelisted repositories have been processed. Exit code is `0` if all succeeded, `1` if any failed.

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `MONGO_URI` | `mongodb://localhost:27017/` | MongoDB connection string |
| `MONGO_DB_NAME` | `knowledge_transfer_db` | Database name |
| `ANTHROPIC_API_KEY` | (required) | Anthropic API key |
| `ANTHROPIC_MODEL` | `claude-opus-4-6` | Claude model used for source code analysis |
| `ANTHROPIC_BASE_URL` | `https://api.anthropic.com` | Anthropic API base URL |
| `GIT_TOKEN` | (required for private repos) | Token injected as `oauth2:<token>@` into HTTPS clone URLs |
| `AGENT_TIMEOUT_SECONDS` | `1800` | Wall-clock timeout per repository (seconds) |
| `AGENT_MAX_TURNS` | `100` | Maximum agent conversation turns per repository |
| `AGENT_MAX_VECTORS` | `2000` | Maximum vectors inserted per repository before early stop |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | sentence-transformers model name |
| `EMBEDDING_DIMS` | `384` | Embedding dimensions — must match the model and Atlas index |
| `CLONE_TIMEOUT_SECONDS` | `120` | Timeout for `git clone` |
| `BASH_TIMEOUT_SECONDS` | `60` | Timeout for individual Bash tool calls inside the agent loop |
| `AGENT_API_RETRIES` | `3` | Number of retries on Anthropic rate-limit / server errors |

---

## How to Add a Repository to the Whitelist

Insert a document into the `whitelisted_repositories` collection. The only required fields are `app_name` and `repo_link`.

```javascript
db.getSiblingDB("knowledge_transfer_db").whitelisted_repositories.insertOne({
  // Required
  app_name: "my-app",
  repo_link: "https://github.com/my-org/my-repo",

  // Optional — returned by list_apps() MCP tool
  project_type: "backend",
  team: "platform",

  // Optional — for monorepo sub-directories
  // The agent scopes its analysis to this path within the repo
  project_path: "apps/my-app",

  // Optional — used to enrich vector metadata (not fetched automatically;
  // the agent stores these keys on vectors for downstream use)
  jira_project_key: "MYAPP",
  confluence_space_key: "~MYAPP"
})
```

The agent reads this collection at startup and processes every document it finds. To disable a repository without deleting it, remove the document or add a custom `enabled: false` field and filter in the orchestrator.

### Private Repositories

Set the `GIT_TOKEN` environment variable. The orchestrator injects it as:

```
https://oauth2:<token>@github.com/my-org/my-repo
```

This works with GitHub, GitLab, and any other host that supports OAuth2 bearer tokens in HTTPS clone URLs.

---

## Agent Run Monitoring

Every repository run is tracked in the `agent_runs` collection. Each document is upserted by `(app_name, commit_sha)` and updated at checkpoints every 50 vectors.

### Key fields

| Field | Type | Description |
|---|---|---|
| `app_name` | string | Application name from the whitelist |
| `commit_sha` | string | Full SHA of the cloned commit |
| `status` | string | `running` \| `completed` \| `failed` \| `capped` |
| `turns` | int | Agent conversation turns consumed |
| `vectors_inserted` | int | Vectors written so far |
| `duration_seconds` | float | Total wall-clock time |
| `cap_reason` | string \| null | `timeout` \| `max_turns` \| `max_vectors` (if status is `capped`) |
| `errors` | array | Error messages appended on failure |
| `started_at` | datetime | Run start time (UTC) |
| `updated_at` | datetime | Last checkpoint time (UTC) |

### Example queries

```javascript
// Check recent runs
db.agent_runs.find().sort({ started_at: -1 }).limit(10)

// Find failed runs
db.agent_runs.find({ status: "failed" })

// Find runs that hit a cap
db.agent_runs.find({ status: "capped" }, { app_name: 1, cap_reason: 1, vectors_inserted: 1 })

// Count vectors per app
db.document_vectors.aggregate([
  { $group: { _id: "$app_name", count: { $sum: 1 } } },
  { $sort: { count: -1 } }
])
```

---

## Agent Limits

Three independent caps prevent runaway jobs:

| Limit | Variable | Default | Behaviour |
|---|---|---|---|
| Timeout | `AGENT_TIMEOUT_SECONDS` | 1800 s | A background timer fires; the current turn finishes and then the loop exits |
| Max turns | `AGENT_MAX_TURNS` | 100 | The loop exits before the next API call |
| Max vectors | `AGENT_MAX_VECTORS` | 2000 | The loop exits after the turn that crossed the threshold |

When a cap is hit, the run is recorded with `status: capped` and a `cap_reason`. Vectors already written are preserved. You can re-run the agent to continue from where it left off (unchanged chunks are skipped via content hashing).

---

## Framework Detection

The agent auto-detects the repository's primary framework by checking for well-known marker files in order:

| Marker file | Detected framework |
|---|---|
| `angular.json` | Angular |
| `nest-cli.json` | NestJS |
| `next.config.js` / `next.config.ts` | Next.js |
| `nuxt.config.js` / `nuxt.config.ts` | Nuxt |
| `pom.xml` | Java |
| `build.gradle` | Java/Kotlin |
| `pyproject.toml` | Python |
| `setup.py` | Python |
| `package.json` | Node.js |

If no marker is found, framework is recorded as `unknown`. The framework value is stored on every vector document and can be used as a filter in `search_codebase`.

---

## Docker

The root `Dockerfile` uses a multi-stage build. To build and run vector-agent:

```bash
# Build
docker build --target vector-agent -t vector-agent .

# Run
docker run --rm \
  -e ANTHROPIC_API_KEY=sk-ant-... \
  -e MONGO_URI="mongodb://user:password@mongo-host:27017/" \
  vector-agent
```

The Docker image copies `skills/knowledge-transfer/SKILL.md` to `/app/skill.md` and sets `SKILL_MD_PATH=/app/skill.md`, which is the prompt the agent uses to guide its vectorization behaviour.

---

## Key Source Files

| File | Purpose |
|---|---|
| `main.py` | Entry point — instantiates and runs `Orchestrator` |
| `app/operations/orchestrator.py` | Fetches whitelist, clones each repo, dispatches to `AgentRunner` |
| `app/operations/agent_runner.py` | Claude agent loop with Bash/Read/Glob tools and run checkpointing |
| `app/operations/scanner.py` | Framework detection from marker files |
| `app/operations/chunk_enricher.py` | Generates per-chunk questions and summaries via Claude |
| `app/operations/file_preparator.py` | Reads files, strips boilerplate, splits into semantic chunks |
| `app/operations/import_extractor.py` | Tree-sitter AST parsing for import graph metadata |
| `app/db/repository.py` | MongoDB write operations (upsert vectors, run checkpoints) |
| `app/core/config.py` | All environment variable bindings and defaults |
| `app/core/constants.py` | Tool definitions, field name constants, exclusion lists |
