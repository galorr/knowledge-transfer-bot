---
name: nx-graph
description: Traverse the Nx project dependency graph for a target app or lib, map all external libs it depends on (NgModule + exported symbols actually used), and return a structured summary for enriching vector metadata. Internal analysis only — no files are written.
when_to_use: "Triggered automatically from knowledge-transfer when an Nx monorepo is detected. Not invoked directly by users."
argument-hint: "<app-or-lib-name> [--timeout=<seconds>] [--transitive]"
disable-model-invocation: false
context: fork
agent: general-purpose
effort: high
allowed-tools: Bash, Read, Glob, Grep
---

# nx-graph — Nx Dependency Analyzer

Analyze the Nx project dependency graph for a target app or lib. Map all external lib dependencies, the NgModules and symbols each lib exports and which are actually used by the target. Return a structured summary to the calling skill (knowledge-transfer) for use as vector metadata enrichment. No files are written.

## Required Inputs
- An Nx monorepo (current working directory must contain `nx.json`)
- Target app or lib name, passed as `$ARGUMENTS` (e.g., `my-app`)
- Optional `--timeout=<seconds>` to override the default 60-second warning threshold
- Optional `--transitive` flag to include transitive lib dependencies (one level deeper)

## Output

Returns a structured in-memory summary to the calling skill:

```json
{
  "app": "<targetApp>",
  "graphSource": "nx-graph | import-scan",
  "framework": "Angular | NestJS | ...",
  "libs": [
    {
      "name": "<lib-name>",
      "pathAlias": "@scope/lib-name",
      "root": "packages/libs/group/lib-name",
      "group": "<group>",
      "usedSymbols": ["SymbolA", "SymbolB"],
      "usedNgModules": ["SomeModule"],
      "symbolCount": 2,
      "status": "mapped | skipped_timeout | no_barrel | import_scan"
    }
  ],
  "libCount": 10,
  "mappedCount": 9,
  "skippedCount": 1,
  "elapsed": 42
}
```

This summary is passed back to knowledge-transfer and stored as `nx_graph_context` in the vector metadata for each file in the project.

---

## Timeout Defaults

| Setting | Default | CLI override |
|---------|---------|-------------|
| `TIMEOUT_WARN` | 60s | `--timeout=N` sets this |
| `TIMEOUT_LIB` | 15s | not overridable per-lib |
| `TIMEOUT_GRAPH` | 30s | not overridable |

Record `startTime` at the beginning of Phase 0. All elapsed-time checks compare `now - startTime` to these thresholds.

---

## Timeout Checkpoint Protocol

Whenever elapsed time exceeds `TIMEOUT_WARN`, output this prompt **before continuing**:

```
⏱  nx-graph has been running for <elapsed>s.
   Processed so far: <N> libs mapped, <M> remaining.

   [k] Keep processing remaining libs
   [s] Return partial results now (skip remaining libs)
   [x] Stop immediately and return empty result

   Waiting 30s for response (default: k — keep processing)...
```

Wait up to 30 seconds for user input. If no response arrives, default to `k`. Act accordingly:
- `k` — continue; reset the checkpoint timer
- `s` — skip remaining libs, jump to Phase 4 to finalize the summary
- `x` — exit immediately, return empty result to caller

---

## Workflow

### Phase 0 — Environment check

1. **Verify Nx** — check that `nx.json` exists. If missing, output:
   ```
   ✗ nx-graph requires an Nx monorepo. No nx.json found in the current directory.
   ```
   and return empty result to caller.

2. **Parse arguments** — extract `targetApp` from `$ARGUMENTS`. Strip flags (`--timeout`, `--transitive`) and store separately.

3. **Parse `--timeout`** — if provided, set `TIMEOUT_WARN` to the given value.

4. **Locate `targetRoot`** — resolve the target's source directory:
   - Run: `npx nx show project <targetApp> --json 2>/dev/null` with a 10-second timeout.
   - Parse the `root` field. This is `targetRoot` (e.g., `packages/apps/my-app`).
   - If the command times out or returns no `root`, fall back:
     ```bash
     find . -maxdepth 5 -type d -name "<targetApp>" | grep -v node_modules | head -3
     ```

5. **Record `startTime`** for elapsed-time tracking.

---

### Phase 1 — Project graph extraction

Extract the full Nx project dependency graph using two strategies (fast path first).

#### Strategy A — `nx graph --file` (fast path)

```bash
timeout <TIMEOUT_GRAPH> npx nx graph --file=/tmp/nx-graph-<targetApp>.json 2>/dev/null
```

If successful, parse `/tmp/nx-graph-<targetApp>.json`:
```json
{
  "graph": {
    "nodes": { "<project-name>": { "type": "app"|"lib", "data": { "root": "...", "tags": [...] } } },
    "dependencies": { "<project-name>": [ { "target": "<dep-name>", "type": "static"|"dynamic"|"implicit" } ] }
  }
}
```

Store `nodes` and `dependencies` for Phase 2. Mark graph source as `"nx-graph"`.

If `timeout` exits with code 124, log:
```
⚠ nx graph --file timed out after <TIMEOUT_GRAPH>s. Falling back to import scan.
```
Proceed to Strategy B.

#### Strategy B — Import scan fallback

1. Collect all TypeScript import paths from the target's source:
   ```bash
   grep -r -E "from ['"]@" <targetRoot>/src --include="*.ts" -h | \
     grep -oP "from ['\"]@[^'\"]+['\"]" | grep -oP "@[^'\"]+" | sort -u
   ```
2. Read `tsconfig.base.json` (or `tsconfig.json`) at the repo root. Extract the `paths` map.
3. Cross-reference import paths against `paths` to build a provisional lib list as `discoveredLibs`.

Mark graph source as `"import-scan"`.

---

### Phase 2 — Identify lib dependencies

**If graph JSON available (Strategy A):**
1. Get the target's direct deps: `graph.dependencies["<targetApp>"]`.
2. Filter to `type: "lib"` nodes only.
3. If `--transitive` flag set: collect each direct lib's lib dependencies one level deep.
4. If direct-lib count > 10 and `--transitive` not set, ask:
   ```
   Found <N> direct lib dependencies. Include transitive lib deps too?
   This will increase analysis time. (y/n, default: n)
   ```
5. Deduplicate and produce `libList: [{ name, root, pathAlias }]`.

**If using import-scan (Strategy B):**
- Use `discoveredLibs` directly as `libList`.

**Time checkpoint:** After building `libList`, if elapsed > `TIMEOUT_WARN`, run the timeout checkpoint protocol.

---

### Phase 3 — Per-lib symbol mapping

For each lib in `libList`:

#### 3.1 Record lib start time

#### 3.2 Find the lib's public barrel

Priority order:
1. `<lib.root>/src/index.ts`
2. `<lib.root>/src/public-api.ts`
3. `<lib.root>/index.ts`
4. `<lib.root>/public-api.ts`
5. `find <lib.root> -maxdepth 3 -name "index.ts" | head -1`

If none found, mark `status: "no_barrel"` and continue.

Parse exported symbols from the barrel:
- `export { X, Y } from './...'`
- `export * from './...'`
- `export class X`, `export interface X`, `export function X`, `export const X`
- NgModule declarations → mark as `NgModule` type

#### 3.3 Find which symbols the target uses from this lib

```bash
grep -r -E "from ['\"]<pathAlias>['\"]" <targetRoot>/src --include="*.ts" -h | \
  grep -oP "(?<=\{ )[^}]+" | tr ',' '\n' | tr -d ' ' | sort | uniq -c | sort -rn
```

Also check NgModules used in Angular `imports: []`:
```bash
grep -r "imports:.*\[" <targetRoot>/src --include="*.ts" -A50 | \
  grep -oP "[A-Z][A-Za-z]+Module"
```

Cross-reference against this lib's exported NgModules to get `usedNgModules`.

#### 3.4 Per-lib timeout guard

If `now - libStartTime > TIMEOUT_LIB`, log:
```
⚠ Lib <lib.name> took >15s, marking as skipped_timeout and continuing.
```
Set `status: "skipped_timeout"` with empty symbol lists.

#### 3.5 Derive `group`

Parse `lib.root` (e.g., `packages/libs/shared/my-lib`). Group = segment immediately before the lib name. Default to `"other"` if structure doesn't match.

#### 3.6 Accumulate result

Append to the in-memory `libs` array:
```json
{
  "name": "<lib.name>",
  "pathAlias": "<pathAlias>",
  "root": "<lib.root>",
  "group": "<group>",
  "usedSymbols": ["..."],
  "usedNgModules": ["..."],
  "symbolCount": N,
  "status": "mapped"
}
```

#### 3.7 Progress report

```
[<n>/<total>] Mapped lib: <lib.name> (<symbolCount> used symbols)
```

#### 3.8 Time checkpoint (every 5 libs)

If elapsed > `TIMEOUT_WARN`, run the timeout checkpoint protocol.

---

### Phase 4 — Return summary to caller

Return the complete structured summary:

```json
{
  "app": "<targetApp>",
  "graphSource": "nx-graph | import-scan",
  "libs": [ ... ],
  "libCount": N,
  "mappedCount": N,
  "skippedCount": N,
  "elapsed": N
}
```

Log:
```
nx-graph complete — <targetApp>: <mappedCount>/<libCount> libs mapped in <elapsed>s
```

The calling skill (knowledge-transfer) stores this summary as `nx_graph_context` in the vector metadata for every file belonging to this project.

---

## Key Rules

- **No file output.** This skill is purely analytical. It never creates directories, writes files, or modifies the repository.
- **Read-only against source.** Only `Bash`, `Read`, `Glob`, and `Grep` are used — all reads, no writes.
- **Graceful degradation.** If `nx graph` is unavailable, fall back to import-scan. If a lib's barrel is missing, mark `no_barrel` and continue. If the Nx toolchain fails entirely, return an empty result with a clear error message.
- **Nx monorepo only.** If `nx.json` is not present, return empty result immediately.
- **Never block on timeouts.** Always provide a checkpoint prompt with a default action. Silence defaults to keep processing.
