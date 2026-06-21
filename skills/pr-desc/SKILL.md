---
name: pr-desc
description: Generate a structured pull request description from the current branch's git diff and optional codebase context. Outputs four sections: What, Why, How to Test, Risks.
when_to_use: "Trigger when a user wants to generate or draft a PR description for the current branch. Trigger phrases: 'generate PR description', 'write PR body', 'draft PR', 'pr-desc'."
argument-hint: "[--base <ref>] [--context <extra-hint>] [--repo <app-name>]"
disable-model-invocation: false
context: fork
agent: general-purpose
effort: low
allowed-tools: Bash, mcp__knowledge-transfer__search_codebase
---

# pr-desc — Generate Structured Pull Request Descriptions

Generate a clear, structured PR description from the current branch's diff. Output exactly four sections in plain markdown: What, Why, How to Test, and Risks. Optionally enriched with codebase context from the knowledge base.

## Required Inputs

- A git repository (current working directory must be a git repo with at least one commit on a branch diverging from base)
- Optional: `--base <ref>` — base branch or ref to diff against (default: auto-detect from `origin/HEAD`)
- Optional: `--context <text>` — extra hint for the Why section (e.g. ticket summary, motivation)
- Optional: `--repo <app-name>` — if provided, searches the knowledge base for related context to enrich the description

## Workflow

### Step 1 — Parse arguments

Extract flags from `$ARGUMENTS`:
- `--base <ref>` → `BASE_REF`
- `--context <text>` → `EXTRA_CONTEXT`
- `--repo <app-name>` → `REPO_NAME`

### Step 2 — Verify git repo and detect base

```bash
git rev-parse --show-toplevel
```

If this fails, stop: "Error: not inside a git repository."

If `--base` was not provided, auto-detect:
```bash
git rev-parse --abbrev-ref origin/HEAD
```
Fall back through: `origin/main`, `origin/master`, `origin/develop`, `main`, `master`.

Verify the resolved base ref exists:
```bash
git rev-parse --verify <BASE_REF>
```

### Step 3 — Gather git data

Run these commands and capture their output:

```bash
# Current branch name
git rev-parse --abbrev-ref HEAD

# Commits on this branch vs base
git log <BASE_REF>..HEAD --pretty=format:"%h %s%n%b%n---"

# Diffstat (summary of changed files)
git diff <BASE_REF>...HEAD --stat

# Full diff
git diff <BASE_REF>...HEAD
```

Apply these caps before sending to the model:
- Diff: truncate at 60,000 characters
- Commit log: truncate at 6,000 characters
- Diffstat: truncate at 4,000 characters

If the diff is empty, stop: "Error: no diff between HEAD and `<BASE_REF>`. Did you commit your changes, or is your branch already up-to-date with base?"

### Step 4 — Search knowledge base for context (optional)

If `--repo` was provided and the knowledge-transfer MCP server is available, search for context relevant to the changed files:

```
mcp__knowledge-transfer__search_codebase {
  "query": "<branch name and key changed file names>",
  "app_name": "<REPO_NAME>",
  "limit": 5
}
```

Use the returned chunks to enrich the Why section (understanding what the changed components do) and the How to Test section (understanding existing test patterns). Store as `kb_context`.

If the MCP server is unavailable or `--repo` was not provided, set `kb_context = null` and continue.

### Step 5 — Generate the PR description

Using the gathered data, produce a PR description with exactly these four sections in order, in plain markdown:

---

```markdown
## What
2–4 sentences in plain language describing what changed. Reference the most
impactful files or symbols by name. No bullets here — prose only.

## Why
The motivation. Use the branch name, commit messages, extra context, and
knowledge-base context if available. If genuine context is missing, write
ONE bullet starting with "- Context:" containing your best inference from
the commits, and append "[needs author input]" at the end of that bullet.

## How to Test
3–6 concrete bullets. Each bullet is something a reviewer can actually do.
Include exact commands when relevant (e.g. `npm test -- auth.spec.ts`,
`curl -X POST /api/endpoint`). If new automated tests were added, mention
them in the first bullet.

## Risks
2–4 bullets focused on: blast radius, irreversible changes, performance,
security, backwards compatibility, missing test coverage, migrations or
schema changes, generated or lock files. If genuinely low-risk, say so
in one short bullet rather than padding.
```

---

Hard rules for generation:
- Do NOT wrap the output in code fences
- Do NOT include any section other than the four above
- Do NOT include a title — only the body
- Do NOT invent facts not present in the diff, commits, or context
- Keep total output under ~400 words

### Step 6 — Output

Print the generated PR description to stdout.

Also write it to `.git/PR_BODY.md` so it can be used with:
```bash
gh pr create --title "..." --body-file .git/PR_BODY.md
```

Log the file path after writing:
```
[wrote body to .git/PR_BODY.md]
```

---

## Example Invocations

```
/pr-desc
/pr-desc --base origin/main
/pr-desc --context "Fixes the race condition reported in issue #42"
/pr-desc --base origin/develop --repo my-backend --context "Adds retry logic to payment processor"
```

## Notes

- The skill reads only from the current git repo. It does not push, create, or modify any branch.
- If the diff is large (>60k characters), it is truncated. The most important changes are usually near the top of the diff — work with what is available.
- The `--repo` flag improves the Why and How to Test sections by pulling in prior knowledge about what the changed files do, but is entirely optional.
- To use the output with the GitHub CLI: `gh pr create --title "Your title" --body-file .git/PR_BODY.md`
