---
name: ask-codebase
description: Answer natural-language questions about any repository stored in the knowledge base. Searches pre-vectorized documentation and returns direct, cited answers.
when_to_use: "Trigger when a user asks a question about a codebase, e.g. 'How does auth work in my-app?', 'Where are the Mongo queries?', 'What env vars are required?'"
argument-hint: "<question> [--repo <app-name>]"
disable-model-invocation: false
context: fork
agent: general-purpose
effort: medium
allowed-tools: Bash, Read, Glob, Grep, mcp__knowledge-transfer__search_codebase, mcp__knowledge-transfer__get_app_context
---

# ask-codebase — Natural Language Q&A About Any Repository

Answer any technical question about a repository by searching the knowledge base of pre-vectorized documentation. Return a direct, well-cited answer that stands alone — the user cannot see the source files.

## Required Inputs

- A question in plain English (passed as `$ARGUMENTS`)
- Optionally: `--repo <app-name>` to scope the search to a specific repository. If not provided, search across all available repositories.

## Workflow

### Step 1 — Parse arguments

Extract the question and optional `--repo` flag from `$ARGUMENTS`.

```
question = everything before --repo flag (or the full argument if no flag)
repo     = value after --repo, or null (search all repos)
```

### Step 2 — Retrieve app context (if repo specified)

If `--repo` was provided, call `get_app_context` to load the high-level overview and architecture for that repository:

```
mcp__knowledge-transfer__get_app_context {
  "app_name": "<repo>"
}
```

This returns synthesis vectors (overview, architecture, dependency map, integrations, onboarding) that orient the answer in the app's overall structure. Store the result as `app_context`.

### Step 3 — Search the knowledge base

Call `search_codebase` with the user's question (and optional repo filter):

```
mcp__knowledge-transfer__search_codebase {
  "query": "<question>",
  "app_name": "<repo or null>",
  "limit": 10
}
```

The search performs multi-vector similarity matching against content, chunk summaries, and hypothetical questions to surface the most relevant code chunks. Store the returned chunks as `search_results`.

If the first search returns fewer than 3 relevant results, try a rephrased version of the question or break it into sub-queries (e.g., "auth validation" → "authentication middleware" + "token verification").

### Step 4 — Formulate the answer

Using `app_context` and `search_results`, write a direct answer. Structure it as:

```markdown
<Direct answer in 1–3 sentences>

**Details**
<Supporting explanation with specific references. Cite each source as `path/to/file:line` or `path/to/file` when no line is available. Quote short snippets only when they materially help — never paste large blocks.>

**Where to look**
- `path/to/key-file.ts` — <one-line description of why it's relevant>
- `path/to/another-file.ts` — <one-line description>
```

Rules for a good answer:
- Lead with the answer, not background
- If the repo genuinely does not do the thing asked, say so and show what was checked
- If the question is ambiguous, answer the most likely interpretation and note the assumption
- Keep total length under ~400 words
- Never invent file paths or line numbers not present in `search_results`

### Step 5 — Handle missing context

If `search_results` returns no relevant matches:
1. Report: "No relevant documentation found in the knowledge base for this question."
2. Suggest: "Try running the knowledge-transfer skill to index this repository first, or rephrase the question."

If `get_app_context` fails (repo not found in knowledge base):
1. Report which repos are available (if the MCP tool supports listing)
2. Suggest running knowledge-transfer to index the missing repo

---

## Example Invocations

```
/ask-codebase How is authentication handled?
/ask-codebase Where are the database queries for the user table? --repo my-backend
/ask-codebase What environment variables are required at startup? --repo api-service
/ask-codebase What does the ProductListComponent do?
```

## Notes

- This skill queries pre-indexed documentation. For live, always-current analysis of a repo that has not been indexed, use `Grep` and `Read` tools directly instead.
- The quality of answers depends on the completeness of the knowledge base. Repos indexed with the knowledge-transfer skill will return richer results.
- If the knowledge base is empty or the MCP server is unavailable, fall back gracefully: attempt to answer using `Grep` and `Read` on the current working directory if it is a git repo, and note the limitation.
