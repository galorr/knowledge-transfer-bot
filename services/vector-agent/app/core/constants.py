from app.core.enums import Framework

EXCLUDED_DIRS: frozenset = frozenset({
    "node_modules", "dist", "build", ".git", "coverage",
    "__pycache__", ".next", ".angular",
})

INCLUDED_EXTENSIONS: frozenset = frozenset({
    ".md", ".ts", ".js", ".py", ".go", ".java", ".kt",
    ".rs", ".html", ".yaml", ".yml", ".json",
})

FORBIDDEN_PATTERNS: frozenset = frozenset({
    ".env", "credentials", "secrets", ".pem", ".key", ".p12",
    ".pfx", ".p8", "serviceAccountKey.json", "id_rsa", "id_ed25519",
    "id_ecdsa", "kubeconfig", ".kube", ".aws", ".gcp", ".token",
    ".secret", ".npmrc", ".pypirc", ".netrc",
})

IMPORT_BLOCKLIST: frozenset = frozenset({
    # Python stdlib
    "os", "sys", "re", "json", "io", "abc", "ast", "copy", "math",
    "time", "datetime", "pathlib", "typing", "collections", "itertools",
    "functools", "logging", "hashlib", "threading", "subprocess",
    "dataclasses", "enum", "unittest", "http", "urllib", "socket",
    "asyncio", "contextlib", "traceback", "inspect", "warnings",
    # Python heavy third-party
    "pydantic", "fastapi", "flask", "django", "sqlalchemy", "requests",
    "httpx", "aiohttp", "numpy", "pandas", "pytest",
    # Node/TS stdlib equivalents
    "fs", "path", "child_process", "https", "url", "stream",
    "util", "events", "crypto", "buffer", "assert",
    # Heavy front-end/back-end third-party
    "react", "react-dom", "vue", "svelte", "lodash", "rxjs",
    "express", "koa", "axios", "moment", "date-fns", "ramda", "zone.js",
    "@angular/core", "@angular/common", "@angular/forms",
    "@angular/router", "@angular/platform-browser",
    "@nestjs/common", "@nestjs/core", "@nestjs/platform-express",
    # Go stdlib
    "fmt", "net", "strings", "strconv", "encoding/json",
    "context", "sync", "errors",
    # Java stdlib
    "java.lang", "java.util", "java.io", "java.nio", "java.net", "java.math",
})

# Import source prefixes that signal monorepo-internal dependencies (HIGH importance).
# These are generic workspace examples. Add your own monorepo prefixes via the
# MONOREPO_IMPORT_PREFIXES environment variable (comma-separated).
MONOREPO_IMPORT_PREFIXES: tuple = (
    "@app/",
    "@workspace/",
    "@shared/",
    "@libs/",
    "@core/",
)

# ---------------------------------------------------------------------------
# ImportExtractor — extension groups and Tree-sitter node-type names
# ---------------------------------------------------------------------------

JS_TS_EXTENSIONS: frozenset = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"})
TS_ONLY_EXTENSIONS: frozenset = frozenset({".ts", ".tsx"})
JS_ONLY_EXTENSIONS: frozenset = frozenset({".js", ".jsx", ".mjs", ".cjs"})
JAVA_EXTENSIONS: frozenset = frozenset({".java"})
KOTLIN_EXTENSIONS: frozenset = frozenset({".kt", ".kts"})

# Relative import prefix that also signals a cross-module boundary (HIGH importance).
CROSS_MODULE_RELATIVE_PREFIX: str = "../../"

# Tree-sitter node types used during AST traversal
TS_NODE_IMPORT_STATEMENT: str = "import_statement"
TS_NODE_CALL_EXPRESSION: str = "call_expression"
TS_NODE_IMPORT_FROM_STATEMENT: str = "import_from_statement"
TS_NODE_IMPORT_DECLARATION: str = "import_declaration"
TS_NODE_STRING: str = "string"
TS_NODE_IDENTIFIER: str = "identifier"
TS_NODE_ARGUMENTS: str = "arguments"
TS_NODE_IMPORT_CLAUSE: str = "import_clause"
TS_NODE_NAMED_IMPORTS: str = "named_imports"
TS_NODE_DOTTED_NAME: str = "dotted_name"
TS_NODE_ALIASED_IMPORT: str = "aliased_import"
TS_NODE_SCOPED_IDENTIFIER: str = "scoped_identifier"
TS_NODE_INTERPRETED_STRING_LITERAL: str = "interpreted_string_literal"

IMPORTANCE_HIGH: str = "high"
IMPORTANCE_NORMAL: str = "normal"

# Ordered: first match wins. More specific filenames before generic ones.
FRAMEWORK_DETECTION_TABLE: list = [
    ("angular.json",    Framework.ANGULAR),
    ("nest-cli.json",   Framework.NESTJS),
    ("next.config.js",  Framework.NEXTJS),
    ("next.config.ts",  Framework.NEXTJS),
    ("nuxt.config.js",  Framework.NUXT),
    ("nuxt.config.ts",  Framework.NUXT),
    ("pom.xml",         Framework.JAVA),
    ("build.gradle",    Framework.JAVA_KOTLIN),
    ("pyproject.toml",  Framework.PYTHON),
    ("setup.py",        Framework.PYTHON),
    ("package.json",    Framework.NODEJS),
]

BASH_TOOL: dict = {
    "name": "Bash",
    "description": "Execute a shell command in the cloned repository directory and return stdout+stderr.",
    "input_schema": {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "The shell command to run.",
            },
        },
        "required": ["command"],
    },
}

READ_TOOL: dict = {
    "name": "Read",
    "description": "Read the full contents of a file from the cloned repository.",
    "input_schema": {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Absolute or relative path to the file to read.",
            },
        },
        "required": ["file_path"],
    },
}

GLOB_TOOL: dict = {
    "name": "Glob",
    "description": "Find files matching a glob pattern in the cloned repository.",
    "input_schema": {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "Glob pattern relative to the repository root (e.g. 'src/**/*.ts').",
            },
        },
        "required": ["pattern"],
    },
}

LIST_FILES_TOOL: dict = {
    "name": "ListFiles",
    "description": (
        "Return a clean list of tracked source files in the cloned repository. "
        "Internally runs `git ls-files` so .gitignore rules are respected automatically — "
        "untracked and ignored files are excluded. "
        "Results are filtered by extension and exclude forbidden patterns and build directories."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "directory": {
                "type": "string",
                "description": (
                    "Directory to scope the file list to, relative to the repo root. "
                    "Use '.' for the full repository. "
                    "Example: 'src/my-feature'"
                ),
            },
            "extensions": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Optional list of file extensions to include (e.g. [\".ts\", \".py\"]). "
                    "Defaults to the agent's standard INCLUDED_EXTENSIONS set."
                ),
            },
        },
        "required": [],
    },
}

EXTRACT_IMPORTS_TOOL: dict = {
    "name": "ExtractImports",
    "description": (
        "Parse a source file using Tree-sitter and return a structured list of its imports, "
        "ranked by importance. Monorepo-internal imports (those starting with workspace prefixes "
        "or going up directory levels) are marked HIGH importance. "
        "stdlib and heavy third-party packages are filtered out. "
        "Each import entry includes the symbol usage count from the file body."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": (
                    "Path to the source file to parse, relative to the repository root. "
                    "Supported languages: TypeScript, JavaScript, Python, Go, Java."
                ),
            },
        },
        "required": ["file_path"],
    },
}

RESOLVE_IMPORT_TOOL: dict = {
    "name": "ResolveImport",
    "description": (
        "Resolve a TypeScript/JavaScript path alias (e.g. '@workspace/utils') to the actual "
        "file path on disk using the compilerOptions.paths map from tsconfig. "
        "Returns the resolved relative file path so it can be passed to Read or ExtractImports. "
        "Call this whenever ExtractImports returns a HIGH-importance import whose source starts "
        "with a monorepo prefix — resolving it lets you analyse the dependency file directly."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "import_source": {
                "type": "string",
                "description": (
                    "The raw import string as it appears in source code, "
                    "e.g. '@workspace/utils' or '@libs/auth/index'."
                ),
            },
            "paths": {
                "type": "object",
                "description": (
                    "The compilerOptions.paths map from tsconfig.base.json (or equivalent). "
                    "Keys are alias patterns (e.g. '@workspace/utils', '@libs/*'), "
                    "values are arrays of relative path globs "
                    "(e.g. ['./packages/libs/utils/src/public-api']). "
                    "Pass the full paths object as parsed from the tsconfig file."
                ),
            },
        },
        "required": ["import_source", "paths"],
    },
}

PREPARE_FILE_TOOL: dict = {
    "name": "PrepareFile",
    "description": (
        "Read a source file, strip generated boilerplate, split it into semantic chunks, "
        "and extract its imports — all in one call. "
        "Returns pre-sized chunks ready for insert_document_vector, import metadata identical "
        "to ExtractImports, and basic file stats. "
        "Use this instead of Read + ExtractImports for every file in Phase 3. "
        "The raw file content never enters the conversation context, saving tokens."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": (
                    "Path to the file to prepare, relative to the repository root."
                ),
            },
        },
        "required": ["file_path"],
    },
}

INSERT_DOCUMENT_VECTOR_TOOL: dict = {
    "name": "insert_document_vector",
    "description": (
        "Store vector embeddings for one file in the MongoDB knowledge_transfer_db. "
        "The file content must be split into semantic chunks (200–500 tokens each) "
        "before calling this tool. Each chunk gets its own embedding for high-precision retrieval. "
        "Call this once per file, passing all chunks together in the `chunks` array."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Relative path of the file within the repository.",
            },
            "chunks": {
                "type": "array",
                "description": (
                    "Ordered list of semantic chunks for this file. "
                    "Each chunk should be 200–500 tokens (roughly a paragraph or logical section). "
                    "Prefer splitting on headings, class boundaries, or function groups."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "chunk_index": {
                            "type": "integer",
                            "description": "Zero-based position of this chunk within the file.",
                        },
                        "chunk_text": {
                            "type": "string",
                            "description": "The cleaned text of this chunk to embed.",
                        },
                    },
                    "required": ["chunk_index", "chunk_text"],
                },
                "minItems": 1,
            },
            "repo_target_root": {
                "type": "string",
                "description": "Sub-root for monorepos (use '.' for single-project repos).",
            },
            "nx_graph_context": {
                "type": "object",
                "description": (
                    "Nx dependency graph summary produced by the nx-graph skill. "
                    "Present only for apps inside an Nx monorepo. Contains libs, "
                    "libCount, mappedCount, graphSource, elapsed. Omit if not available."
                ),
            },
            "github_context": {
                "type": "object",
                "description": "Optional GitHub metadata (PRs, commits, README summary).",
            },
            "jira_context": {
                "type": "object",
                "description": "Optional Jira ticket metadata.",
            },
            "confluence_context": {
                "type": "object",
                "description": "Optional Confluence page metadata.",
            },
            "feature_flags": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional feature flag names referenced in this file.",
            },
            "datadog_context": {
                "type": "object",
                "description": "Optional Datadog APM metadata.",
            },
            "summary": {
                "type": "string",
                "description": (
                    "One-paragraph human-readable summary of the file's purpose, "
                    "key exports/functions, and role in the application. Generated by the agent."
                ),
            },
            "metadata": {
                "type": "object",
                "description": (
                    "Structured import metadata extracted by ExtractImports. "
                    "Contains `importantDependencies` (list of workspace-internal module paths "
                    "this file depends on) and `dependents` (reserved for future use, pass [])."
                ),
                "properties": {
                    "importantDependencies": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of monorepo-internal or cross-module import sources.",
                    },
                    "dependents": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Reserved. Pass an empty array.",
                    },
                },
            },
        },
        "required": ["file_path", "chunks"],
    },
}

# ---------------------------------------------------------------------------
# MongoDB document field names — document_vectors collection
# ---------------------------------------------------------------------------

F_APP_NAME = "app_name"
F_FILE_PATH = "file_path"
F_FRAMEWORK = "framework"
F_COMMIT_SHA = "commit_sha"
F_LAST_UPDATED = "last_updated"
F_ORIGIN_TYPE = "origin_type"
F_REPO_TARGET_ROOT = "repo_target_root"
F_CONTENT_HASH = "content_hash"

# Vector fields
F_VECTOR = "vector"
F_QUESTIONS_VECTORS = "questions_vectors"
F_SUMMARY_VECTOR = "summary_vector"

# Chunk fields
F_CHUNK_INDEX = "chunk_index"
F_CHUNK_TEXT = "chunk_text"
F_CHUNK_SUMMARY = "chunk_summary"
F_QUESTIONS = "questions"
F_SUMMARY = "summary"

# Context / metadata fields
F_FEATURE_FLAGS = "feature_flags"
F_GITHUB_CONTEXT = "github_context"
F_JIRA_CONTEXT = "jira_context"
F_CONFLUENCE_CONTEXT = "confluence_context"
F_DATADOG_CONTEXT = "datadog_context"
F_NX_GRAPH_CONTEXT = "nx_graph_context"
F_METADATA = "metadata"
F_AGENT_RUN_ID = "agent_run_id"
F_WHITELIST_REPO_ID = "whitelist_repo_id"

# ---------------------------------------------------------------------------
# MongoDB document field names — whitelisted_repositories collection
# ---------------------------------------------------------------------------

F_REPO_LINK = "repo_link"
F_LAST_RUN_AT = "last_run_at"

# ---------------------------------------------------------------------------
# MongoDB document field names — agent_runs collection
# ---------------------------------------------------------------------------

F_STATUS = "status"
F_STARTED_AT = "started_at"
F_UPDATED_AT = "updated_at"
F_TURNS = "turns"
F_VECTORS_INSERTED = "vectors_inserted"
F_LAST_FILE = "last_file"
F_CAP_REASON = "cap_reason"
F_ERRORS = "errors"
F_DURATION_SECONDS = "duration_seconds"

# ---------------------------------------------------------------------------
# MongoDB document field names — handovers collection
# ---------------------------------------------------------------------------

F_NAMESPACE = "namespace"
F_KIND = "kind"
F_SESSION = "session"
F_AGENT = "agent"
F_TEXT = "text"
F_META = "meta"
F_EMBEDDING = "embedding"
F_TS = "ts"

HANDOVERS_COLLECTION = "handovers"

# ---------------------------------------------------------------------------
# Tool names (must match the "name" field in each tool dict above)
# ---------------------------------------------------------------------------

TOOL_NAME_BASH = "Bash"
TOOL_NAME_READ = "Read"
TOOL_NAME_GLOB = "Glob"
TOOL_NAME_LIST_FILES = "ListFiles"
TOOL_NAME_EXTRACT_IMPORTS = "ExtractImports"
TOOL_NAME_RESOLVE_IMPORT = "ResolveImport"
TOOL_NAME_PREPARE_FILE = "PrepareFile"
TOOL_NAME_INSERT = "insert_document_vector"

# ---------------------------------------------------------------------------
# Run status values — agent_runs.status enum
# ---------------------------------------------------------------------------

RUN_STATUS_RUNNING = "running"
RUN_STATUS_COMPLETED = "completed"
RUN_STATUS_FAILED = "failed"
RUN_STATUS_CAPPED = "capped"

# ---------------------------------------------------------------------------
# Cap reason values — agent_runs.cap_reason enum
# ---------------------------------------------------------------------------

CAP_REASON_TIMEOUT = "timeout"
CAP_REASON_MAX_TURNS = "max_turns"
CAP_REASON_MAX_VECTORS = "max_vectors"
