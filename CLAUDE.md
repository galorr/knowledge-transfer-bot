# knowledge-transfer-bot

A generic two-service knowledge-transfer and semantic search system for any codebase.

## Architecture

- **vector-agent** (`services/vector-agent/`) — Write-side. Clones repositories, analyzes source code using Claude, generates vector embeddings, and stores them in MongoDB. Runs as a scheduled job.
- **knowledge-transfer-mcp** (`services/knowledge-transfer-mcp/`) — Read-side. A FastMCP server exposing semantic search over the stored vectors to any MCP client (Claude Code, Claude Desktop, etc.).

## Quick local start

```bash
# Start MongoDB
docker compose up -d mongodb

# Configure env
cp .env.example .env
# edit .env: set ANTHROPIC_API_KEY and MONGO_URI

# Run vector-agent (indexes repos from whitelisted_repositories collection)
cd services/vector-agent && uv sync && uv run python main.py

# Start MCP server (for Claude Code / Claude Desktop integration)
docker compose up -d knowledge-transfer-mcp
```

## Key files

| File | Role |
|------|------|
| `services/vector-agent/app/operations/orchestrator.py` | Main loop: fetch repos, clone, run agent |
| `services/vector-agent/app/operations/agent_runner.py` | Claude agent loop with tools |
| `services/vector-agent/app/core/config.py` | All env vars and defaults |
| `services/vector-agent/app/core/constants.py` | Blocklists, tool defs, field names |
| `services/knowledge-transfer-mcp/server.py` | FastMCP app — 6 tools |
| `services/knowledge-transfer-mcp/app/db/repository.py` | Vector search (Atlas + brute-force fallback) |

## Environment variables

See `.env.example` for all available variables. Minimum required:
- `ANTHROPIC_API_KEY` — Anthropic API key
- `MONGO_URI` — MongoDB connection string

## Skills

- `skills/knowledge-transfer/SKILL.md` — Full codebase vectorization agent
- `skills/kt-vectorize/SKILL.md` — Inline vectorization for Claude Code sessions
- `skills/ask-codebase/SKILL.md` — Natural-language Q&A over indexed repos
- `skills/pr-desc/SKILL.md` — Structured PR description generation
- `skills/nx-graph/SKILL.md` — Nx monorepo dependency analysis
