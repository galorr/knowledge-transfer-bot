# Vector Schema — document_vectors

Primary collection. One document per semantic chunk per source file per repository.

## Collection

`knowledge_transfer_db.document_vectors`

## Document Schema

```json
{
  "app_name":          "string",
  "namespace":         "string",
  "repo_target_root":  "string",
  "file_path":         "string",
  "chunk_index":       "integer",
  "chunk_text":        "string",
  "commit_sha":        "string",
  "framework":         "string",
  "content_hash":      "string",
  "vector":            "[float × 384]",
  "questions":         ["string"],
  "questions_vectors": "[[float × 384]]",
  "chunk_summary":     "string",
  "summary_vector":    "[float × 384]",
  "summary":           "string",
  "last_updated":      "date",
  "github_context":    "object",
  "external_context":  "object"
}
```

## Field Reference

| Field | Type | Description |
|-------|------|-------------|
| `app_name` | string | Human-readable application name (e.g. `my-app`, `api-service`) |
| `namespace` | string | Optional grouping namespace for multi-tenant deployments. Allows isolating vectors for different organizations or projects within the same database. Defaults to `"default"` if not provided. Example values: `"team-alpha"`, `"org-acme"`, `"personal"`. |
| `repo_target_root` | string | Monorepo project root relative to repo root; `.` for polyrepos |
| `file_path` | string | File path relative to repo root |
| `chunk_index` | integer | Zero-based position of this chunk within its source file |
| `chunk_text` | string | The raw text of this semantic chunk (200–500 tokens) |
| `commit_sha` | string | Full git SHA at time of vectorization |
| `framework` | string | Detected framework — see `Framework` enum |
| `content_hash` | string | SHA-256 of `chunk_text`; used for incremental update detection |
| `vector` | float[384] | Embedding of `chunk_text` (content vector) |
| `questions` | string[] | 3–5 hypothetical questions this chunk perfectly answers (LLM-generated) |
| `questions_vectors` | float[384][] | One embedding per question in `questions` |
| `chunk_summary` | string | One-sentence plain-English description of the chunk (LLM-generated) |
| `summary_vector` | float[384] | Embedding of `chunk_summary` |
| `summary` | string | Agent-generated file-level summary (shared across all chunks of a file) |
| `last_updated` | date | UTC timestamp of last upsert |
| `github_context` | object | README, recent PRs, recent commits fetched from GitHub MCP |
| `external_context` | object | Optional additional context from external sources (issue tracker, wiki, feature flags, APM, etc.) — structure depends on configured MCP integrations |

## Upsert Key

Documents are upserted on the composite key `(app_name, namespace, repo_target_root, file_path, chunk_index)`.
A re-run for the same chunk updates the existing document in place only when `content_hash` changes.

## Namespace Field

The `namespace` field enables multi-tenant usage of a single knowledge base deployment:

- **Default behavior**: if not provided, defaults to `"default"`. All documents without an explicit namespace are grouped together.
- **Scoped queries**: the `search_codebase` and `get_app_context` MCP tools accept a `namespace` parameter to restrict results to a specific tenant or group.
- **Example use cases**:
  - Separate namespaces per team: `"team-backend"`, `"team-frontend"`
  - Separate namespaces per client: `"client-acme"`, `"client-globex"`
  - Separate namespaces per environment: `"staging"`, `"production"`
- **App name uniqueness**: within a namespace, `app_name` must be unique. The same `app_name` may exist in different namespaces independently.

## Multi-vector search scoring

At query time the MCP service embeds the user query once, then computes:
- `content_sim` — cosine similarity against `vector`
- `questions_sim` — max cosine similarity across all `questions_vectors`
- `summary_sim` — cosine similarity against `summary_vector`

Final score = `max(content_sim, questions_sim, summary_sim)`.

## Indexes

```js
db.document_vectors.createIndex(
  { namespace: 1, app_name: 1, repo_target_root: 1, file_path: 1, chunk_index: 1 },
  { unique: true, name: "ns_app_file_chunk_unique" }
)
db.document_vectors.createIndex({ namespace: 1, app_name: 1 }, { name: "ns_app_name" })
db.document_vectors.createIndex({ namespace: 1, app_name: 1, commit_sha: 1 }, { name: "ns_app_commit" })
db.document_vectors.createIndex({ app_name: 1 }, { name: "app_name" })
db.document_vectors.createIndex({ app_name: 1, commit_sha: 1 }, { name: "app_commit" })
```
