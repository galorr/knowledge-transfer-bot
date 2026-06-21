from app.core.config import VECTORS_COLLECTION, AGENT_RUNS_COLLECTION, WHITELIST_COLLECTION
from app.core.enums import ProjectType, OriginType

# ---------------------------------------------------------------------------
# document_vectors
# Upsert key: (app_name, repo_target_root, file_path)
# Vector dimension: 384 (all-MiniLM-L6-v2)
# ---------------------------------------------------------------------------

DOCUMENT_VECTORS_SCHEMA = {
    "collMod": VECTORS_COLLECTION,
    "validator": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["app_name", "repo_target_root", "file_path", "chunk_index", "vector", "content_hash", "last_updated", "origin_type"],
            "additionalProperties": True,
            "properties": {
                "app_name": {
                    "bsonType": "string",
                    "description": "Human-readable application name from the whitelist (e.g. 'my-app').",
                },
                "origin_type": {
                    "bsonType": "string",
                    "enum": [t.value for t in OriginType],
                    "description": "Source system that produced this vector (GIT, JIRA, BACKSTAGE).",
                },
                "repo_target_root": {
                    "bsonType": "string",
                    "description": "Sub-root within the repo for monorepos. '.' for single-project repos.",
                },
                "file_path": {
                    "bsonType": "string",
                    "description": "Relative file path within the repository.",
                },
                "chunk_index": {
                    "bsonType": "int",
                    "description": "Zero-based index of this chunk within its source file.",
                },
                "chunk_text": {
                    "bsonType": ["string", "null"],
                    "description": "The raw text of this semantic chunk (200–500 tokens).",
                },
                "commit_sha": {
                    "bsonType": ["string", "null"],
                    "description": "Full git commit SHA at the time of vectorization.",
                },
                "framework": {
                    "bsonType": ["string", "null"],
                    "description": "Detected framework (e.g. Python, NestJS, Go).",
                },
                "content_hash": {
                    "bsonType": "string",
                    "description": "SHA-256 hex digest of chunk_text. Used for change detection.",
                },
                "summary": {
                    "bsonType": ["string", "null"],
                    "description": "One-paragraph agent-generated summary of the file's purpose and role.",
                },
                "vector": {
                    "bsonType": "array",
                    "minItems": 384,
                    "maxItems": 384,
                    "items": {"bsonType": "double"},
                    "description": "384-dimension content embedding of chunk_text.",
                },
                "questions": {
                    "bsonType": "array",
                    "items": {"bsonType": "string"},
                    "description": "3–5 hypothetical questions this chunk perfectly answers (LLM-generated).",
                },
                "questions_vectors": {
                    "bsonType": "array",
                    "items": {
                        "bsonType": "array",
                        "minItems": 384,
                        "maxItems": 384,
                        "items": {"bsonType": "double"},
                    },
                    "description": "One 384-dim embedding per hypothetical question.",
                },
                "chunk_summary": {
                    "bsonType": ["string", "null"],
                    "description": "One-sentence plain-English description of the chunk (LLM-generated).",
                },
                "summary_vector": {
                    "bsonType": ["array", "null"],
                    "items": {"bsonType": "double"},
                    "description": "384-dim embedding of chunk_summary. Null when summary generation failed.",
                },
                "last_updated": {
                    "bsonType": "date",
                    "description": "UTC timestamp of the last upsert.",
                },
                "github_context": {
                    "bsonType": "object",
                    "description": "Optional GitHub metadata (PRs, commits, README summary).",
                },
                "jira_context": {
                    "bsonType": "object",
                    "description": "Optional Jira ticket metadata.",
                },
                "confluence_context": {
                    "bsonType": "object",
                    "description": "Optional Confluence page metadata.",
                },
                "feature_flags": {
                    "bsonType": "array",
                    "items": {"bsonType": "string"},
                    "description": "Feature flag names referenced in this file.",
                },
                "datadog_context": {
                    "bsonType": "object",
                    "description": "Optional Datadog APM metadata.",
                },
                "nx_graph_context": {
                    "bsonType": "object",
                    "description": "Nx dependency graph summary (libs, libCount, mappedCount, graphSource, elapsed). Present only for apps inside an Nx monorepo.",
                },
                "agent_run_id": {
                    "bsonType": "objectId",
                    "description": "Reference to the agent_runs._id document that produced this vector.",
                },
                "whitelist_repo_id": {
                    "bsonType": "objectId",
                    "description": "Reference to the whitelisted_repositories._id document for this repo.",
                },
            },
        }
    },
    "validationLevel": "moderate",
    "validationAction": "warn",
}

DOCUMENT_VECTORS_INDEXES = [
    {
        "key": [("app_name", 1), ("repo_target_root", 1), ("file_path", 1), ("chunk_index", 1)],
        "name": "app_file_chunk_unique",
        "unique": True,
    },
    {
        "key": [("app_name", 1)],
        "name": "app_name",
    },
    {
        "key": [("app_name", 1), ("commit_sha", 1)],
        "name": "app_commit",
    },
    {
        "key": [("app_name", 1), ("last_updated", -1)],
        "name": "app_name_last_updated",
    },
]

# ---------------------------------------------------------------------------
# agent_runs
# Upsert key: (app_name, commit_sha)
# One document per app+commit run, updated incrementally throughout the agent loop.
# ---------------------------------------------------------------------------

AGENT_RUNS_SCHEMA = {
    "collMod": AGENT_RUNS_COLLECTION,
    "validator": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["app_name", "commit_sha", "status", "started_at", "updated_at", "origin_type"],
            "additionalProperties": True,
            "properties": {
                "app_name": {
                    "bsonType": "string",
                    "description": "Human-readable application name from the whitelist (e.g. 'my-app').",
                },
                "origin_type": {
                    "bsonType": "string",
                    "enum": [t.value for t in OriginType],
                    "description": "Source system that triggered this run (GIT, JIRA, BACKSTAGE).",
                },
                "commit_sha": {
                    "bsonType": "string",
                    "description": "Full git commit SHA that triggered this run.",
                },
                "status": {
                    "bsonType": "string",
                    "enum": ["running", "completed", "failed", "capped"],
                    "description": (
                        "Current run state. 'capped' means the run was stopped early "
                        "by a limit (timeout, max_turns, or max_vectors)."
                    ),
                },
                "started_at": {
                    "bsonType": "date",
                    "description": "UTC timestamp when the agent run began.",
                },
                "updated_at": {
                    "bsonType": "date",
                    "description": "UTC timestamp of the last checkpoint write.",
                },
                "duration_seconds": {
                    "bsonType": ["double", "int", "null"],
                    "description": "Elapsed wall-clock seconds. Set on terminal status transitions.",
                },
                "turns": {
                    "bsonType": ["int", "null"],
                    "description": "Number of agent turns completed.",
                },
                "vectors_inserted": {
                    "bsonType": ["int", "null"],
                    "description": "Cumulative count of vectors successfully written to document_vectors.",
                },
                "last_file": {
                    "bsonType": ["string", "null"],
                    "description": "Relative path of the last file successfully vectorized.",
                },
                "cap_reason": {
                    "bsonType": ["string", "null"],
                    "enum": ["timeout", "max_turns", "max_vectors", None],
                    "description": "Populated when status is 'capped'. Null otherwise.",
                },
                "errors": {
                    "bsonType": "array",
                    "items": {"bsonType": "string"},
                    "description": "Accumulated per-file or API error messages during the run.",
                },
                "whitelist_repo_id": {
                    "bsonType": "objectId",
                    "description": "Reference to the whitelisted_repositories._id document for this run.",
                },
            },
        }
    },
    "validationLevel": "moderate",
    "validationAction": "warn",
}

AGENT_RUNS_INDEXES = [
    {
        "key": [("app_name", 1), ("commit_sha", 1)],
        "name": "app_commit_unique",
        "unique": True,
    },
    {
        "key": [("status", 1)],
        "name": "status",
    },
    {
        "key": [("started_at", -1)],
        "name": "started_at_desc",
    },
]

# ---------------------------------------------------------------------------
# whitelisted_repositories
# _id: auto-generated MongoDB ObjectId
# repo_name derived at runtime from repo_link path (owner/repo)
# ---------------------------------------------------------------------------

WHITELISTED_REPOSITORIES_SCHEMA = {
    "collMod": WHITELIST_COLLECTION,
    "validator": {
        "$jsonSchema": {
            "bsonType": "object",
            "required": ["app_name", "repo_link", "project_type"],
            "additionalProperties": True,
            "properties": {
                "_id": {
                    "bsonType": "objectId",
                    "description": "Auto-generated MongoDB ObjectId.",
                },
                "app_name": {
                    "bsonType": "string",
                    "description": "Human-readable application name (e.g. 'my-app').",
                },
                "project_path": {
                    "bsonType": "string",
                    "description": "Relative path to the project root inside the repo. Used for monorepos (e.g. 'packages/my-app').",
                },
                "repo_link": {
                    "bsonType": "string",
                    "description": "Full HTTPS URL of the git repository (e.g. 'https://github.com/your-org/your-repo'). owner/repo is derived from this URL.",
                },
                "project_type": {
                    "bsonType": "string",
                    "enum": [t.value for t in ProjectType],
                    "description": "Project classification. One of: UI_APP, BACKEND_APP, LIB, CLI, INFRA, DATA_PIPELINE, MONOREPO.",
                },
                "team": {
                    "bsonType": "string",
                    "description": "Owning team name (e.g. 'platform', 'frontend', 'backend').",
                },
                "jira_project_key": {
                    "bsonType": "string",
                    "description": "Jira project key for this repo (e.g. 'PROJ'). Used by the agent to scope ticket queries.",
                },
                "confluence_space_key": {
                    "bsonType": "string",
                    "description": "Confluence space key to search for related docs (e.g. 'ENG'). Used by the agent for external context enrichment.",
                },
                "last_run_at": {
                    "bsonType": ["date", "null"],
                    "description": "UTC timestamp of the last successful agent run. Written back by the orchestrator on completion.",
                },
            },
        }
    },
    "validationLevel": "strict",
    "validationAction": "error",
}

WHITELISTED_REPOSITORIES_INDEXES = [
    {
        "key": [("repo_link", 1)],
        "name": "repo_link_unique",
        "unique": True,
    },
    {
        "key": [("app_name", 1)],
        "name": "app_name_unique",
        "unique": True,
    },
]
