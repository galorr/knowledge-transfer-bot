---
name: kt-vectorize
description: On-demand KT vectorization, run INLINE inside Claude Code (no nested claude -p). Enumerates + batches files, generates chunks via subagents, reads/writes staging Mongo. Per-nx-project fan-out.
allowed-tools: Bash, Read, Glob, Grep, Agent
---

You are running the **inline** KT vectorizer. Do NOT call `claude -p` and do NOT run
`run-kt-anytime.sh` (its step calls `claude -p`, blocked inside a Claude Code session).
YOU orchestrate: discover context, enumerate files in three categories, split into
batches, dispatch one subagent per batch to write a `chunks.json` slice, generate
synthesis vectors, then run the deterministic embed/upsert helper via Bash.

## Paths & caps

- KT_DIR = `${KT_DIR:?KT_DIR is not set — export KT_DIR=/path/to/knowledge-transfer-bot}`
- SKILL_MD = `${KT_SKILL_MD:?KT_SKILL_MD is not set — export KT_SKILL_MD=/path/to/kt-vectorize/SKILL.md}`
- OUT_DIR = `${KT_OUT_DIR:?KT_OUT_DIR is not set — export KT_OUT_DIR=/path/to/kt-output}`
- REPO_DIR = **the current working directory** (cwd). It MUST be a git repo. If `git -C . rev-parse --is-inside-work-tree` fails, **stop immediately** and tell the user: "Error: cwd is not a git repository. cd into the repo you want to vectorize and re-run." Do NOT fall back to any hardcoded repo path.
- **FILES_PER_AGENT = 70** (max files per generation subagent — the context-window ceiling), **MAX_CHUNKS = 200** per batch.
- **HARD STOPS (abort, don't run): MAX_PROJECTS = 20**, **MAX_REPO_FILES = 250** (counted after filtering). If an nx fan-out resolves to **>20 targets**, or a **whole-repo (`.`) target has >250 filtered files**, STOP — do not dispatch any subagent — print the count and tell the user to scope the run (project name / `TARGET_ROOT=<subdir>` / `PROJECTS` subset). Only proceed past a hard stop if the user explicitly says to override.
- Soft fan-out budget (warn + confirm): if a fan-out would exceed **~600 filtered files total** or **>10 targets**, tell the user the size and ask to confirm or narrow scope before proceeding.

## File filters (applied during enumeration)

**INCLUDED_EXTENSIONS** — only process these file types:
`.md`, `.ts`, `.js`, `.py`, `.go`, `.java`, `.kt`, `.rs`, `.html`, `.yaml`, `.yml`, `.json`

**EXCLUDED_DIRS** — skip these directories even if git-tracked:
`node_modules`, `dist`, `build`, `.angular`, `coverage`, `__pycache__`, `.next`

**FORBIDDEN_PATTERNS** — never send these to an LLM subagent (secrets / credentials):
`.env`, `credentials`, `secrets`, `.pem`, `.key`, `.p12`, `kubeconfig`, `.npmrc`, `.netrc`, `pip.conf`

## Logging convention

Emit progress lines throughout using these prefixes:
- `[KT]` — normal progress (phase start, file counts, batch dispatch)
- `[KT ⚠]` — warning (skipped files, partial data, MCP unavailable)
- `[KT ✗]` — error or skip (failed subagent, empty target)
- `[KT ✓]` — success checkpoint (batch complete, embed done, target done)

---

## Step 1 — Parse `$ARGUMENTS`

- `dry-run` / `--dry-run` → `DRY_RUN=1` (skip staging write).
- token containing `/` like `apps/...` or `libs/...` → single scoped run, `TARGET_ROOT` = that path, app_name = basename.
- any other bare token → a single nx project name.
- no scope token → fan out.

---

## Step 2 — Validate & refresh the repo (once)

First verify the cwd is a git repo:
```bash
git rev-parse --is-inside-work-tree
```
If this fails → **STOP** with: "Error: cwd (`<cwd>`) is not a git repository. cd into the repo you want to vectorize and re-run."

Then refresh:
```bash
git checkout "$(git symbolic-ref refs/remotes/origin/HEAD 2>/dev/null | sed 's|refs/remotes/origin/||')" && git pull --ff-only
```
Tell the user you're switching to the default branch. Capture `commit=$(git rev-parse HEAD)` here — reuse it everywhere.

---

## Step 3 — Resolve targets as (app_name, repo_target_root) pairs

Use `npx --no-install nx ...` so a non-Nx repo never triggers a download. Check `<REPO_DIR>/nx.json` first.
- **TARGET_ROOT path**: one pair (app_name = basename, root = path). Never needs nx.
- **Single project name `<P>`**: `root=$(cd <REPO_DIR> && npx --no-install nx show project "<P>" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["root"])')`, app_name=`<P>`. If empty/fails → whole-repo: root=`.`, app_name=`<P>`.
- **Fan-out**: if `nx.json` exists, `npx --no-install nx show projects` → resolve each root, **skip roots == `.`**. If no `nx.json` or none found → ONE whole-repo target: root=`.`, app_name = git remote `owner/repo` (strip scheme/user/host + `.git`) else folder name.

State the resolved target list. **Apply the HARD STOPS first** (>20 targets → STOP). Then apply the soft fan-out budget check.

---

## Step 4 — Per-target: pre-flight discovery

Run this discovery block **once per target** before any file enumeration. Store all results — they are injected into every subagent prompt for this target.

### 4a — Framework detection

Check for config files in `<REPO_DIR>` (and `<root>` if different):
```bash
ls <REPO_DIR>/angular.json <REPO_DIR>/nest-cli.json <REPO_DIR>/next.config.* \
   <REPO_DIR>/nuxt.config.* <REPO_DIR>/go.mod <REPO_DIR>/Cargo.toml \
   <REPO_DIR>/pom.xml <REPO_DIR>/build.gradle <REPO_DIR>/pyproject.toml \
   <REPO_DIR>/package.json 2>/dev/null
```
Map first match → `framework` string: `angular.json`→`Angular`, `nest-cli.json`→`NestJS`, `next.config.*`→`Next.js`, `nuxt.config.*`→`Nuxt`, `go.mod`→`Go`, `Cargo.toml`→`Rust`, `pom.xml`/`build.gradle`→`Java/Kotlin`, `pyproject.toml`→`Python`, `package.json`→`Node.js`, none→`Unknown`.

Log: `[KT] framework: <framework>`

### 4b — TypeScript path alias extraction

Only run if framework is Angular, NestJS, Next.js, or Node.js. Check in order: `tsconfig.base.json` at repo root → `tsconfig.json` at repo root → `tsconfig.json` at `<root>`:
```bash
cat <REPO_DIR>/tsconfig.base.json 2>/dev/null || cat <REPO_DIR>/tsconfig.json 2>/dev/null
```
Extract `compilerOptions.paths` as `tsconfigPaths` (JSON object). Derive `aliasedPrefixes` = unique namespace prefixes from the keys (e.g. `@myorg/*` → `@myorg/`). If no tsconfig or no paths, set both to `{}` / `[]`.

Log: `[KT] aliasedPrefixes: <list>` (or "none" if empty)

### 4c — Nx graph context (Nx monorepos only)

Only run if `<REPO_DIR>/nx.json` exists AND the target is a specific app (not whole-repo). Derive the Nx project name from `root` via `npx --no-install nx show projects` or by reading `<root>/project.json`. Then run:
```bash
# /nx-graph is a slash command — invoke it as a subagent prompt if available,
# or fall back to: npx --no-install nx graph --file=/tmp/nx-graph-<tag>.json
```
Store result as `nx_graph_context` object: `{libs: [...], libCount: N, graphSource: "nx-graph"}`. If unavailable or fails, set `nx_graph_context = null` and log `[KT ⚠] nx_graph_context unavailable`.

### 4d — External context enrichment (optional, ≤8 MCP calls total)

Best-effort: gather external context to enrich every vector. If an MCP server is unavailable, skip that source gracefully and log `[KT ⚠] <source> unavailable`. Budget: **≤8 MCP calls total** across all sources for this target.

Collect into `external_context` object:
- **github_context**: repo README summary, last 5 PR titles, last 10 commit messages (GitHub MCP, ~2 calls)
- Any additional optional sources (issue tracker, wiki, feature flags, APM) if MCP servers are configured — use at most 1 call per source

If all sources unavailable, set `external_context = {}`.

Log: `[KT] external_context: github=<yes/no> optional_sources=<list or none>`

---

## Step 5 — Per-target: enumerate, filter, and batch (three categories)

Build **three separate file lists** per target. Each category carries its own `repo_target_root` tag so subagents attach the correct metadata to every chunk.

### 5a — App files (repo_target_root = `<root>`)

```bash
git -C <REPO_DIR> ls-files -- <root> \
  | grep -E '\.(md|ts|js|py|go|java|kt|rs|html|yaml|yml|json)$' \
  | grep -vE '(^|/)(node_modules|dist|build|\.angular|coverage|__pycache__|\.next)/' \
  | grep -viE '(\.env$|/\.env\.|credentials|secrets|\.pem$|\.key$|\.p12$|kubeconfig|\.npmrc$|\.netrc$|pip\.conf$)' \
  > /tmp/kt-<tag>-app.txt
```
(When `root` is `.`, omit the `-- .` argument.)

**HARD STOP check on this count.** If whole-repo and >250 files → STOP. Apply soft budget check across all categories combined.

### 5b — Lib files (repo_target_root = each lib's root — only if `nx_graph_context` has libs)

For each lib in `nx_graph_context.libs`:
```bash
git -C <REPO_DIR> ls-files -- <lib.root>/src \
  | grep -E '\.(ts|js)$' \
  | grep -vE '(^|/)(node_modules|dist|__pycache__)/' \
  > /tmp/kt-<tag>-lib-<libname>.txt
```
Empty lib file lists are silently skipped. Each lib is an independent batch group with `repo_target_root = <lib.root>`.

### 5c — Cross-cutting docs (repo_target_root = `.`)

```bash
git -C <REPO_DIR> ls-files \
  | grep -E '^(README|CHANGELOG|CONTRIBUTING|ARCHITECTURE).*\.(md|txt)$|^docs/.*\.md$' \
  | head -20 \
  > /tmp/kt-<tag>-docs.txt
# Also include root config files:
echo "nx.json angular.json tsconfig.base.json package.json" \
  | tr ' ' '\n' \
  | xargs -I{} sh -c 'test -f <REPO_DIR>/{} && echo {}' \
  >> /tmp/kt-<tag>-docs.txt
```

### Batching

For each file list (app, each lib, docs), run `split -l 70` to produce batches. Tag batches: `<tag>-app-b1`, `<tag>-lib-<libname>-b1`, `<tag>-docs-b1`. Each batch carries its own `repo_target_root`.

Log: `[KT] <app>: app=<N> files (<B> batches), libs=<L> targets, docs=<D> files`

---

## Step 6 — Per batch: generate chunks.json via a subagent (SEQUENTIAL)

Read `<KT_DIR>/claude-code-prompt-batch.md` once. For EACH batch, one at a time (do not parallelize — bounds peak context/token use), dispatch a general-purpose subagent whose prompt = that file's contents + this block:

```
== Run parameters ==
- SKILL.md (optional reference): <SKILL_MD>
- app_name: <app>
- repo_target_root: <repo_target_root for this batch>
- commit_sha: <commit>
- framework: <framework>
- tsconfigPaths: <tsconfigPaths JSON or {}>
- aliasedPrefixes: <aliasedPrefixes JSON array or []>
- nx_graph_context: <nx_graph_context JSON or null>
- external_context: <external_context JSON or {}>
- MAX_CHUNKS: 200
- Repo working directory: <REPO_DIR>  (cd here; read paths relative to it)
- Output: write chunks.json to <OUT_DIR>/chunks-<batch-tag>-<run-stamp>.json
- Files to analyze (EXACTLY these, relative to repo root):
<paste the batch's file list>

== Content rules ==
SKIP rules (check first, before reading full content):
- Skip any file whose first 20 lines contain "auto-generated", "DO NOT EDIT", or "Code generated by".
- Skip any line >500 chars with no whitespace (minified code) — omit from all chunks.

Chunking — split by semantic boundaries, not line counts:
- Markdown: split on ## or ### headings; merge sections <400 chars into the next.
- TypeScript/JavaScript/Python/Java/Kotlin: split on zero-indent top-level declarations
  (class, function, def, interface, type, enum, export class/function/const).
- Other formats: fixed-size ~800 char blocks, breaking at newlines.
- Hard ceiling: 2000 chars per chunk. Subdivide oversized sections.
- Target size: ~800 chars. Merge adjacent small sections to avoid fragmentation.

Two-tier summaries per file:
- FILE-LEVEL SUMMARY (2–5 sentences, shared across all chunks of this file):
  Cover what the file does, its role in the app, key exports/classes/functions,
  notable dependencies or patterns. Example: "Defines ProductListComponent, an Angular
  smart component that fetches products via ProductService, applies client-side filters,
  and emits a productSelected output. Uses AsyncPipe and depends on @myorg/ui-table."
- CHUNK-LEVEL SUMMARY (1 sentence per chunk):
  Plain-English description of exactly what this chunk does.

Import classification (include in chunk metadata):
- HIGH-importance: imports starting with any prefix in aliasedPrefixes, OR relative paths
  containing ../../ (cross-module boundary).
- NORMAL: everything else (after filtering stdlib/node_modules).
- If tsconfigPaths is non-empty, resolve HIGH-importance alias imports to actual file paths.

Turn budget: start generating chunk JSON output by turn 15. If file discovery/reading
is not complete by turn 15, emit chunks for what you have and stop reading new files.

Logging: prefix every progress line with [KT], warnings with [KT ⚠], errors with [KT ✗],
completions with [KT ✓].
```

Each subagent returns its chunks.json path + a one-line count. Log: `[KT ✓] batch <batch-tag>: <N> chunks`

---

## Step 7 — Synthesis vectors (one subagent per target, after all file batches)

After all file batches for a target are complete, dispatch one dedicated synthesis subagent. Its prompt:

```
== Synthesis vector generation ==
Generate 5 app-level synthesis chunks for:
- app_name: <app>
- repo_target_root: <root>
- commit_sha: <commit>
- framework: <framework>
- nx_graph_context: <nx_graph_context JSON or null>
- external_context: <external_context JSON or {}>

Output: write chunks.json to <OUT_DIR>/chunks-<tag>-synthesis-<run-stamp>.json

The synthesis chunks are high-level documents that describe the whole app — NOT
individual files. Use virtual file paths (no real file should have these names):
repo_target_root is <root> for all five.

Generate exactly these 5 chunks (file_path / chunk_index / content):

1. <root>/overview / 0
   Business purpose of this app, who uses it, what problems it solves.
   Include team ownership and key product areas if known from external_context.

2. <root>/architecture / 0
   Technical architecture: major modules, data flow, service boundaries, routing
   strategy, state management approach, key patterns used. Reference framework: <framework>.

3. <root>/dependency-map / 0
   (Monorepo only — skip if nx_graph_context is null)
   Every lib this app depends on, what each lib provides, which components in the app
   consume it. Include lib count and key lib names from nx_graph_context.

4. <root>/integrations / 0
   External integrations: APIs called, auth mechanisms, feature flags (from external_context),
   analytics, third-party services, APM spans if available.

5. <root>/onboarding / 0
   Where a new developer should start: key files to read first, core concepts,
   local dev setup notes, gotchas, links to relevant docs from external_context.

For each chunk, include:
- summary (file-level, 2-5 sentences describing the synthesis document)
- chunk_text (the substantive content, ~800–2000 chars)
- chunk_summary (1 sentence)
```

Log: `[KT ✓] synthesis: 5 chunks written to <path>`

---

## Step 8 — Per batch + synthesis: embed + upsert (Bash, nesting-safe)

For every chunks.json produced (file batches AND synthesis), in order:
```bash
DRY_RUN=<0|1> $KT_DIR/embed_and_upsert.sh <chunks.json> <app> <repo_target_root>
```
Pass the correct `repo_target_root` for each batch (app root, lib root, or `.` for docs/synthesis).
Capture the `RESULT <app>: ...` line per batch.

---

## Step 9 — Report

Per target: total files analyzed, batches run, chunks upserted / up-to-date / dry-run / failed, synthesis vectors written.
Mention the staging collection `knowledge_transfer_db.document_vectors`.

Example:
```
[KT ✓] my-app: 142 app files (3 batches) + 2 libs + docs + synthesis
        upserted: 318 chunks | up-to-date: 12 | failed: 0
        staging: knowledge_transfer_db.document_vectors
```

---

## Notes

- Uses your **interactive** Max pool (in-session subagents), not the Agent SDK pool.
- mongosh handles staging auth via MONGODB-OIDC; a browser device-login may appear once.
- Big unattended sweeps are better via the terminal `run-kt-anytime.sh` (same caps,
  env-tunable: FILES_PER_AGENT / MAX_CHUNKS_PER_AGENT / PROJECTS) — run it from a
  plain terminal, not inside Claude Code.
- External context (Step 4d) is best-effort — missing MCP servers don't block the run.
