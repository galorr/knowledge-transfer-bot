---
name: knowledge-transfer
description: Analyze a codebase to extract and vectorize documentation content into vector embeddings for storage in a vector database, enriching it with external context from GitHub.
when_to_use: "Trigger when new documentation vectors need to be generated or updated for a codebase. This skill is typically invoked by an orchestrator for continuous knowledge transfer."
argument-hint: "[required: repo_name (e.g., 'owner/repo-name'), optional: specific directory to focus on]"
disable-model-invocation: false
context: fork
agent: general-purpose
effort: high
allowed-tools: Bash, Read, Glob, Grep, Agent, mcp__github__get_file_contents, mcp__github__search_code, mcp__github__list_commits, mcp__github__list_pull_requests
---

# Knowledge Transfer — Codebase Vectorization Agent

Analyze a codebase, extract documentation content, enrich it with external context (GitHub, etc.), and generate vector embeddings for storage in a MongoDB vector database.

## Required Inputs
- A git repository (current working directory, assumed to be already cloned by the orchestrator)
- `repo_name`: The full name of the repository (e.g., 'owner/repo-name'). This is used for whitelisting and metadata.
- `project_path` (optional): Relative path to the target project inside the repo (e.g., `packages/my-app`). When provided, the repo is treated as a monorepo and the analysis is scoped to this subtree. An nx-graph scan is also performed to map the app's lib dependencies.

## Security — Forbidden Files

Never read or include content from these files. Skip them silently during analysis:
- `.env*`, `credentials.*`, `secrets.*`
- `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.p8`, `serviceAccountKey.json`
- `id_rsa`, `id_ed25519`, `id_ecdsa` (SSH private keys)
- `kubeconfig`, `.kube/config`, `.aws/credentials`, `.gcp/credentials.json`
- `*.token`, `*.secret`
- `.npmrc`, `.pypirc`, `.netrc`

---

## Workflow

The Knowledge Transfer skill operates in several phases to extract, enrich, and vectorize codebase documentation:

1.  **Phase 0 — Pre-flight**: Initializes the environment, locates the repository, verifies its content, detects the git remote, captures the commit SHA, and scopes the analysis to a specific directory if provided.
2.  **Phase 1 — Codebase Discovery & File Identification**: Detects the project framework(s), identifies monorepo structures, runs nx-graph to map lib dependencies, and builds three file lists: app files, lib dependency files, and cross-cutting docs.
3.  **Phase 2 — External Context Gathering**: Collects metadata from external sources like GitHub (README, PRs, commits). This enriches the contextual understanding of the codebase. Additional MCP tools (Jira, Confluence, etc.) may be used if available and configured.
4.  **Phase 3 — Content Extraction and Vectorization**: Iterates through all three file lists in batches, reads each file, generates a substantive summary, and calls `insert_document_vector` with content, summary, and all context metadata.
5.  **Phase 4 — Synthesis Vectors**: Generates 3–5 app-level synthesis vectors (overview, architecture, dependency map, integrations, onboarding guide) that answer holistic questions about the app.
6.  **Phase 5 — Vectorization Summary**: Reports total vectors written, breakdown by category, any skipped files, and MCP failures.

Upon successful completion, the skill reports a summary of its actions. Any errors or skipped files/data points are noted.

---
## Console Logging

At the start of **every phase transition and key checkpoint**, emit a visible log line via:
```bash
printf '\033[1;36m[KT]\033[0m %s\n' "<message>"
```

Use this palette:
- **Cyan bold `[KT]`** — normal phase progress (the format above)
- **Yellow bold `[KT ⚠]`** — warnings (MCP failures, skipped steps): `printf '\033[1;33m[KT ⚠]\033[0m %s\n' "<msg>"`
- **Red bold `[KT ✗]`** — errors / hard stops: `printf '\033[1;31m[KT ✗]\033[0m %s\n' "<msg>"`
- **Green bold `[KT ✓]`** — successful completions: `printf '\033[1;32m[KT ✓]\033[0m %s\n' "<msg>"`

**Required log points** (emit these unconditionally):

| Moment | Message template |
|--------|-----------------|
| Skill start | `Phase 0 — Pre-flight: locating repo…` |
| Repo found | `Repo found at <path> (commit <short-sha>)` |
| project_path set | `Monorepo mode: scoping analysis to <project_path>` |
| Monorepo detected | `Monorepo detected (<manager>): N projects found` |
| targetRoot resolved | `Target: <targetRoot>` |
| nx-graph start | `Running nx-graph on <appName>…` |
| nx-graph done | `nx-graph complete: <N> libs mapped` |
| nx-graph skipped | `⚠ nx-graph skipped: <reason>` |
| Fresh run / rewrite | `Fresh run — initializing vector database at <repo_name>` or `Rewriting vectors (<reason>)` |
| Incremental mode | `Incremental mode: <N> of <M> units changed` |
| Phase 1 start | `Phase 1 — Discovery: detecting framework and units…` |
| Framework detected | `Framework: <name>` |
| Units counted | `Found <N> analyzable units (<breakdown by category>)` |
| Phase 2 start | `Phase 2 — External context: GitHub…` |
| Each MCP result | `GitHub: <N> PRs, <M> commits` |
| MCP failure | `⚠ <tool-name> failed after 3 attempts — continuing without it` |
| Phase 3 start | `Phase 3 — Vectorizing: <N> app files, <M> lib files, <P> cross-cutting docs…` |
| Each batch done | `[<done>/<total>] <file1>, <file2>, …` |
| Phase 4 start | `Phase 4 — Synthesis vectors…` |
| Each synthesis vector | `Generating synthesis vector: <file_path>` |
| Phase 5 start | `Phase 5 — Vectorization Summary…` |

Emit each log line via `Bash` (a single `printf` call) immediately before or after the corresponding action. Keep messages short (one line, no trailing period).

---

### Phase 0 — Pre-flight

1. **Locate the repo** — The orchestrator is responsible for cloning the repository and providing the working directory. This skill assumes the current working directory is the root of the target repository.

2. **Verify repo content** — Run `git log --oneline -3` and `git remote show origin`. If `git log` returns `fatal: ... does not have any commits yet` but `git remote show origin` lists remote branches, the repo needs `git fetch --all` before proceeding.
3. **Detect git remote** — Run `git remote get-url origin` and extract `owner/repo` for GitHub MCP calls. This `owner/repo` string will be used as the `repo_name` for vector storage. If no remote exists, skip GitHub enrichment.
4. **Capture commit SHA** — Run `git rev-parse HEAD` to get the current commit SHA. Store as `commitSha` for metadata.
5. **Resolve `targetRoot`** — If `project_path` was provided by the orchestrator, set `targetRoot = project_path` and treat the repo as a monorepo with the analysis scoped to that subtree. If not provided, `targetRoot = "."` (full repo).
6. **Detect monorepo mode** — `project_path` being set is the authoritative signal that this is a monorepo app. Confirm by checking that `targetRoot` exists as a directory and that `nx.json` is present at the repo root (indicating an Nx monorepo). Store `isMonorepo` and `isNx` flags for use in Phase 1.

### Phase 1 — Codebase Discovery & File Identification

#### 1.1 Detect framework

Check for config files to identify the tech stack:

| File | Framework |
|------|-----------|
| `angular.json` | Angular |
| `nest-cli.json` or `@nestjs/core` in package.json | NestJS |
| `next.config.*` | Next.js |
| `nuxt.config.*` | Nuxt |
| `pyproject.toml` / `setup.py` | Python |
| `go.mod` | Go |
| `Cargo.toml` | Rust |
| `pom.xml` / `build.gradle` | Java/Kotlin |
| `package.json` (generic) | Node.js |

Record the detected framework(s) for later use as metadata.

#### 1.2 Detect monorepo

After detecting the framework, check whether the repo is a monorepo:

| Signal | Monorepo manager |
|--------|-----------------|
| `nx.json` present | Nx |
| `pnpm-workspace.yaml` present | pnpm workspaces |
| `lerna.json` present | Lerna |
| `rush.json` present | Rush |
| `turbo.json` present | Turborepo |
| `packages/` or `apps/` directories with individual `package.json` files | Yarn/npm workspaces |

If a monorepo is detected, identify all projects (apps/libs). For each project, treat it as a separate `targetRoot` for file scanning and metadata.

#### 1.3 Resolve path aliases from tsconfig

Before running nx-graph, read the repo's TypeScript path alias configuration to discover monorepo-internal import prefixes. This tells `ExtractImports` (Phase 3) which imports cross internal boundaries and should be ranked HIGH importance.

**Candidate files** (check in this order, stop at first hit):
1. `tsconfig.base.json` — standard Nx monorepo base config
2. `tsconfig.json` at the repo root
3. `tsconfig.json` inside `targetRoot`

Read whichever file exists first and extract `compilerOptions.paths`. Each key is an alias prefix (e.g. `"@myorg/*"`, `"@shared/"`) — strip the trailing `/*` and store the unique namespace prefixes.

```bash
# Example: extract unique top-level prefixes and the full paths map from tsconfig.base.json
cat tsconfig.base.json | python3 -c "
import json, sys
data = json.load(sys.stdin)
paths = data.get('compilerOptions', {}).get('paths', {})
prefixes = sorted({k.split('/')[0] + '/' for k in paths if k.startswith('@')})
print('PREFIXES:', json.dumps(prefixes))
print('PATHS:', json.dumps(paths))
"
```

Store **two** variables from this output:
- `aliasedPrefixes` — list of unique namespace prefixes (e.g. `["@admin/", "@core/", "@shared/"]`). Used in Phase 3 step 2 to annotate coverage gaps.
- `tsconfigPaths` — the **full** `compilerOptions.paths` object, keyed by alias pattern (e.g. `{"@shared/ui-table": ["./packages/libs/..."]}` ). Passed verbatim to `ResolveImport` in Phase 3 step 2b.

If no tsconfig with paths is found, set `aliasedPrefixes = []` and `tsconfigPaths = {}` and continue — the `ExtractImports` tool will fall back to its built-in prefix list and `ResolveImport` will not be called.

Log the outcome:
- Found: `Path aliases resolved: <N> prefixes from <filename>`
- Not found: `⚠ No tsconfig path aliases found — using built-in prefix list`

#### 1.4 Nx graph analysis (monorepo apps only)

**Trigger condition:** `isMonorepo = true` AND `isNx = true` (i.e. `project_path` was provided and `nx.json` exists at the repo root).

When triggered, run the nx-graph skill against the target app to map its full lib dependency structure:

1. **Derive the app name** from `project_path`. Run:
   ```bash
   npx nx show project --json 2>/dev/null | grep '"name"' | head -1
   ```
   or parse `project.json` inside `targetRoot` for the `"name"` field.

2. **Run nx-graph** — invoke the nx-graph skill with the resolved app name:
   ```
   /nx-graph <appName> --transitive
   ```

3. **Store result as `nx_graph_context`** — the structured JSON returned by nx-graph (containing `libs`, `libCount`, `mappedCount`, `graphSource`, `elapsed`) is stored in memory as `nx_graph_context`. It will be attached as metadata to every vector generated for files within this project in Phase 3.

4. **Graceful degradation** — if nx-graph returns an empty result or errors:
   - Log: `⚠ nx-graph skipped: <reason>`
   - Set `nx_graph_context = null` and continue without it.

#### 1.4 Build file list

Build **three file lists** — app files, dependency lib files, and cross-cutting docs — that together cover the entire app and its dependency surface.

**A. App files** — all source files within `targetRoot`:

Call the `ListFiles` tool with `directory: "<targetRoot>"`. This internally runs `git ls-files`, which automatically respects `.gitignore` rules — untracked and build-artifact files are excluded without any manual grep filtering. The tool also applies the standard extension allowlist and forbidden-pattern blocklist server-side.

```
ListFiles { "directory": "<targetRoot>" }
```

Store the returned `files` array as `appFiles`. Include **everything** — components, services, modules, routes, config files, package.json, README — not just docs.

**B. Lib files** (monorepo only, when `nx_graph_context` is available) — for each lib returned by nx-graph, call `ListFiles` scoped to that lib's source root:

```
ListFiles { "directory": "<lib.root>/src", "extensions": [".ts", ".js"] }
```

Group lib files by `lib.name` so each lib's files share the same `nx_graph_context` metadata. Skip a lib if its root directory doesn't exist.

**C. Cross-cutting docs** — files at the repo root or monorepo root that describe the whole system:
- `README.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `ARCHITECTURE.md`, `docs/**/*.md`
- `nx.json`, `angular.json`, `tsconfig.base.json`, `tsconfig.json` (root only), `package.json` (root only)
- Any `*.md` files directly under `targetRoot`

Log the final counts:
```
Found <N> app files, <M> lib files across <K> libs, <P> cross-cutting docs
```

### Phase 2 — External Context Gathering

Gather external context **upfront in batch** to enrich the metadata for vector documents. All MCP calls in this phase are optional — if a tool is unavailable, note the gap and continue.

**Hard budget: complete all of Phase 2 within 8 tool calls total.** Make each call count — batch or skip rather than retry. If the budget is exhausted, move on to Phase 3 immediately with whatever context has been collected.

#### 2.1 GitHub context

Using the `owner/repo` from Phase 0, make **at most 2 calls**:

- **README + recent PRs**: fetch README via `mcp__github__get_file_contents` (path: `README.md`) — 1 call
- **Recent commits**: fetch last 20 (not 50) via `mcp__github__list_commits` — 1 call

Skip PRs if the README fetch already consumed both GitHub call slots.

This data will be used to enrich the metadata of the generated vectors.

#### 2.2 Optional external context

If additional MCP servers are available and configured (e.g. for issue tracking, wiki/documentation, feature flag management, or APM), gather relevant context using **at most 6 remaining calls** from the Phase 2 budget. Each optional source should use at most 1–2 calls. Skip any source whose MCP server is unavailable — log the gap and continue.

Examples of optional context sources:
- Issue tracker: recent tickets linked to the repository
- Documentation wiki: related pages matching the app name or framework
- Feature flag service: flag names referenced in source files
- APM service: service dependency map (backend services only)

If no optional sources are available, set `external_context = {}` and proceed.

### Phase 3 — Content Extraction and Vectorization

**Start vectorizing no later than turn 15.** If Phases 0–2 have not completed by then, abandon any remaining discovery work, log `⚠ discovery budget exhausted — starting vectorization with partial context`, and proceed with whatever has been collected. Vectorizing with partial context is always better than timing out with zero vectors.

Process **all three file lists** from Phase 1.4 in order: app files → lib files → cross-cutting docs.

Work in batches of 10 files. After each batch, log:
```
[<done>/<total>] batch complete — <file1>, <file2>, …
```

**Call `PrepareFile` and `insert_document_vector` together in the same turn wherever possible** — do not spend a turn calling `PrepareFile` for one file and then wait for the next turn to insert. Process up to 3 files per turn: prepare all 3, then insert all 3.

For **each file**:

1. **Prepare the file** — call `PrepareFile` with the file path:

   ```
   PrepareFile { "file_path": "<relative/path/to/file>" }
   ```

   This single call reads the file, strips generated boilerplate (auto-generated markers, minified lines, template noise), splits it into semantic chunks sized for direct insertion, and runs import extraction — all in Python without the raw content entering this conversation. It returns:
   - `chunks` — array of `{"chunk_index": N, "chunk_text": "..."}` ready for `insert_document_vector`
   - `imports` — same structure as `ExtractImports`: `{"imports": [...], "importantDependencies": [...]}`
   - `line_count` — original file line count
   - `was_cleaned` — whether any boilerplate was removed

   If `PrepareFile` returns `{"error": "..."}`, log the error, skip the file, and continue.

   > **Do not call `Read` or `ExtractImports` separately for files where `PrepareFile` succeeds.** Use `Read` only when you need to inspect a specific part of a file for context (e.g. to write a better summary), and `ExtractImports` only when `PrepareFile` is unavailable for a file type.

1b. **Resolve alias paths** — for each HIGH-importance import in `imports.importantDependencies`, call `ResolveImport` if `tsconfigPaths` is non-empty:

   ```
   ResolveImport {
     "import_source": "<alias-string>",
     "paths": <tsconfigPaths from Phase 1.3>
   }
   ```

   - If `resolved` is returned, add the resolved path to `importantDependencies` in place of (or alongside) the alias string, and optionally call `PrepareFile` or `Read` on the resolved file to deepen the dependency analysis.
   - If `resolved` is `null`, keep the original alias string and continue.
   - Skip this step if `tsconfigPaths = {}` or if the import does not start with any prefix in `aliasedPrefixes`.

2. **Generate a summary** — write 2–5 sentences describing:
   - What this file does and its role in the application
   - Key exports, classes, functions, or components it defines
   - Any notable dependencies it imports or patterns it implements
   This must be substantive. Examples:
   - Good: "Defines `ProductListComponent`, an Angular smart component that fetches products via `ProductService`, applies client-side filters, and emits a `productSelected` output. Uses `AsyncPipe` and depends on `@myorg/ui-table`."
   - Bad: "This file contains product list logic."

3. **Set `repo_target_root`**:
   - App files: use `targetRoot` (e.g. `packages/my-app`)
   - Lib files: use the lib's root (e.g. `packages/libs/shared/ui-table`)
   - Cross-cutting docs: use `"."`

4. **Attach context** — include all relevant metadata:
   - `nx_graph_context`: attach to every app file and lib file (from Phase 1.3). For lib files, the context describes the whole app's dependency graph — this intentionally links the lib back to the app that depends on it.
   - `github_context` and any additional optional context fields: attach to every file from Phase 2 enrichment.

5. **Call `insert_document_vector`** once per file with:
   - `file_path`: relative path from repo root
   - `chunks`: the `chunks` array returned by `PrepareFile` (already split and sized — do not re-chunk)
   - `summary`: the 2–5 sentence summary you generated
   - `repo_target_root`: as determined in step 3
   - All context fields
   - `metadata`: `{"importantDependencies": <imports.importantDependencies from PrepareFile>, "dependents": []}` — omit if `importantDependencies` is empty

### Phase 4 — Synthesis Vectors

After all individual files are vectorized, generate **3–5 synthesis vectors** that describe the app as a whole. These are not tied to a single file — they answer the kinds of questions a developer would ask about the app.

Generate one `insert_document_vector` call for each of the following, using `file_path` values like `<targetRoot>/overview`, `<targetRoot>/architecture`, etc.:

| Vector | `file_path` | What to write in `text_content` and `summary` |
|--------|-------------|-----------------------------------------------|
| **App overview** | `<targetRoot>/overview` | 1–2 paragraphs: what the app does, who uses it, its business purpose. Draw from README, any issue tracker tickets, wiki pages, and your analysis of the codebase. |
| **Architecture** | `<targetRoot>/architecture` | Describe the app's structure: key modules/components, data flow, main services, routing structure, state management approach. Reference specific files and patterns you observed. |
| **Dependency map** | `<targetRoot>/dependency-map` | (Monorepo only) List every lib the app depends on (from `nx_graph_context`), what each lib provides, and which components/services in the app use it. Format as a human-readable inventory. |
| **External integrations** | `<targetRoot>/integrations` | What external systems does the app talk to? APIs, feature flags, analytics, auth providers. Draw from Phase 2 context and any import/config patterns observed in the source. |
| **Onboarding guide** | `<targetRoot>/onboarding` | A developer onboarding summary: where to start reading the code, the most important files to understand first, key concepts, gotchas, and local dev setup notes (from README or scripts). |

For synthesis vectors, set `repo_target_root = targetRoot` and attach all Phase 2 context and `nx_graph_context`.

Log each synthesis vector as it's generated:
```
Generating synthesis vector: <targetRoot>/overview
```

## Summary and Completion

Upon successful completion, report:
- Total vectors written (app files + lib files + cross-cutting docs + synthesis vectors)
- Breakdown: `<N> app files | <M> lib files across <K> libs | <P> cross-cutting docs | <S> synthesis vectors`
- Any skipped files (with reasons) or MCP failures
- Final commit SHA indexed

Any errors or skipped files will also be noted.

---

## References

- No specific templates or output formats are used for vectorization. The output is directly stored in a MongoDB vector database.
