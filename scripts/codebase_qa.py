#!/usr/bin/env python3
"""
codebase-qa
===========
An "ask the codebase anything" bot. Point it at any repo and ask a question
in plain English; it explores the repo with a local LLM (grep / read / glob in
a tool loop) and returns a direct, cited answer.

Every Q&A pair is optionally written to MongoDB (kind="qa"), and prior Q&A for
the same app is recalled first — so repeated or related questions get faster,
more consistent answers and institutional knowledge accumulates.

Usage:
  python scripts/codebase_qa.py "How is auth validated and where?" --repo ~/code/my-app
  python scripts/codebase_qa.py "What env vars are required at startup?" --repo .
  python scripts/codebase_qa.py "Where are Mongo queries and which collections?" \\
      --repo . --app my-app --no-memory

Environment:
  OLLAMA_URL              Default: http://localhost:11434/v1/chat/completions
  CODEBASE_QA_MODEL       Default: qwen3:14b
  CODEBASE_QA_MAX_TURNS   Default: 30
  CODEBASE_QA_NUM_CTX     Default: 32768
  MONGO_URI               MongoDB connection string (optional; enables Q&A recall)
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OLLAMA_URL = os.environ.get(
    "OLLAMA_URL", "http://localhost:11434/v1/chat/completions"
)
MODEL = os.environ.get("CODEBASE_QA_MODEL", "qwen3:14b")
MAX_TURNS = int(os.environ.get("CODEBASE_QA_MAX_TURNS", "30"))
NUM_CTX = int(os.environ.get("CODEBASE_QA_NUM_CTX", "32768"))

MONGO_URI = os.environ.get("MONGO_URI", "")
MONGO_DB = "knowledge_transfer_db"
MONGO_COLLECTION = "document_vectors"

MAX_FILE_BYTES = 200_000
MAX_GREP_MATCHES = 200
MAX_GLOB_MATCHES = 500
MAX_TOOL_OUTPUT = 12_000
IGNORED_DIRS = {
    "node_modules", "dist", "build", "__pycache__",
    ".venv", "venv", ".git", "target", ".next", ".turbo",
    "coverage", ".pytest_cache", ".mypy_cache",
}

SYSTEM_PROMPT = """You are codebase-qa, an expert on THIS repository.

A teammate asks a question; you answer it accurately by reading the code
yourself, then giving a direct, well-cited answer. The asker cannot see the
files — your answer must stand alone.

Tools:
- list_dir / read_file / grep / glob : explore the repo.
- prior_qa(query)                    : retrieve previous Q&A about this repo
                                       from shared memory. Call it FIRST — a
                                       teammate may have asked something similar.

How to answer well:
- Begin with prior_qa() on the question, then list_dir('.') to orient.
- Use grep to locate things before reading whole files. Read only what you need.
- ALWAYS cite concrete evidence as `path:line`. Quote short snippets only when
  they materially help; never paste large blocks.
- Be direct: lead with the answer, then the supporting detail, then "where to
  look" (the key files). If the repo genuinely doesn't do the thing asked, say
  so and show what you checked.
- If the question is ambiguous, answer the most likely interpretation and note
  the assumption.
- When confident, STOP calling tools and give the final answer in markdown:
    a short direct answer, then **Details**, then **Where to look** (file list).
"""


# ---------- path safety ----------

def _safe_path(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    root_resolved = root.resolve()
    if target != root_resolved and root_resolved not in target.parents:
        raise ValueError(f"Path escapes repo root: {rel}")
    return target


def _is_ignored(rel_parts: tuple[str, ...]) -> bool:
    if any(p.startswith(".") and p not in (".",) for p in rel_parts):
        return True
    return any(p in IGNORED_DIRS for p in rel_parts)


# ---------- file tools ----------

def tool_list_dir(root: Path, path: str) -> str:
    p = _safe_path(root, path)
    if not p.exists():
        return f"ERROR: {path} does not exist"
    if not p.is_dir():
        return f"ERROR: {path} is not a directory"
    entries = []
    for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower()))[:200]:
        if child.name.startswith("."):
            continue
        if child.is_dir() and child.name in IGNORED_DIRS:
            continue
        if child.is_dir():
            entries.append(f"dir   {child.name}/")
        else:
            try:
                size = child.stat().st_size
            except OSError:
                size = 0
            entries.append(f"file  {child.name}  ({size} bytes)")
    return "\n".join(entries) or "(empty)"


def tool_read_file(root: Path, path: str) -> str:
    p = _safe_path(root, path)
    if not p.exists():
        return f"ERROR: {path} does not exist"
    if not p.is_file():
        return f"ERROR: {path} is not a file"
    try:
        data = p.read_bytes()[: MAX_FILE_BYTES + 1]
    except OSError as e:
        return f"ERROR: {e}"
    truncated = len(data) > MAX_FILE_BYTES
    text = data[:MAX_FILE_BYTES].decode("utf-8", errors="replace")
    if truncated:
        text += f"\n[... truncated at {MAX_FILE_BYTES} bytes ...]"
    return text


def tool_grep(root: Path, pattern: str, path: str = ".", glob: str | None = None) -> str:
    try:
        regex = re.compile(pattern)
    except re.error as e:
        return f"ERROR: invalid regex: {e}"
    start = _safe_path(root, path)
    if not start.exists():
        return f"ERROR: {path} does not exist"
    matches: list[str] = []
    for fp in start.rglob("*"):
        if not fp.is_file():
            continue
        rel = fp.relative_to(root)
        if _is_ignored(rel.parts):
            continue
        if glob and not fnmatch.fnmatch(fp.name, glob):
            continue
        try:
            with fp.open("r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if regex.search(line):
                        matches.append(f"{rel}:{i}: {line.rstrip()}")
                        if len(matches) >= MAX_GREP_MATCHES:
                            return "\n".join(matches) + "\n[... more matches truncated ...]"
        except (OSError, UnicodeDecodeError):
            continue
    return "\n".join(matches) or "(no matches)"


def tool_glob(root: Path, pattern: str) -> str:
    matches: list[str] = []
    for fp in root.glob(pattern):
        rel = fp.relative_to(root)
        if _is_ignored(rel.parts):
            continue
        matches.append(str(rel))
        if len(matches) >= MAX_GLOB_MATCHES:
            break
    return "\n".join(matches) or "(no matches)"


# ---------- MongoDB Q&A memory (optional) ----------

_mongo_collection = None


def _get_mongo_collection():
    global _mongo_collection
    if _mongo_collection is not None:
        return _mongo_collection
    if not MONGO_URI:
        raise RuntimeError(
            "MONGO_URI is not set. Q&A memory is disabled. "
            "Set MONGO_URI to enable recall."
        )
    try:
        from pymongo import MongoClient
    except ImportError as e:
        raise RuntimeError("pymongo is not installed. Run: pip install pymongo") from e
    try:
        client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
        client.admin.command("ping")
    except Exception as e:
        raise RuntimeError(f"Cannot connect to MongoDB: {e}") from e
    _mongo_collection = client[MONGO_DB][MONGO_COLLECTION]
    return _mongo_collection


def _save_qa(question: str, answer: str, app: str) -> None:
    """Persist a Q&A pair to MongoDB."""
    coll = _get_mongo_collection()
    coll.insert_one({
        "type": "qa",
        "app": app,
        "question": question,
        "answer": answer,
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })


def _recall_qa(query: str, app: str, limit: int = 4) -> list[dict[str, Any]]:
    """Retrieve recent Q&A pairs for this app from MongoDB."""
    coll = _get_mongo_collection()
    results = list(
        coll.find(
            {"type": "qa", "app": app},
            {"_id": 0, "question": 1, "answer": 1, "ts": 1},
        )
        .sort("ts", -1)
        .limit(limit * 3)
    )
    # Simple keyword filter: prefer entries whose question overlaps with the query
    query_words = set(query.lower().split())
    scored = []
    for r in results:
        q_words = set(r.get("question", "").lower().split())
        overlap = len(query_words & q_words)
        scored.append((overlap, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in scored[:limit]]


def tool_prior_qa(query: str, app: str) -> str:
    try:
        results = _recall_qa(query, app)
        if not results:
            return "(no prior Q&A found for this app)"
        lines = []
        for i, r in enumerate(results, 1):
            lines.append(f"[{i}] Q: {r.get('question', '')}")
            lines.append(f"    A: {r.get('answer', '').strip()[:500]}")
            lines.append(f"    (recorded: {r.get('ts', '?')})")
            lines.append("")
        return "\n".join(lines).strip()
    except RuntimeError as e:
        return f"MEMORY UNAVAILABLE: {e}"


# ---------- tool schema ----------

TOOLS = [
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List files/subdirs at a path relative to repo root.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Relative path. '.' for root."}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": f"Read a file relative to repo root. Truncated at {MAX_FILE_BYTES} bytes.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "grep",
        "description": f"Search a Python regex across files (max {MAX_GREP_MATCHES} hits as path:line: text).",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"},
            "path": {"type": "string"},
            "glob": {"type": "string", "description": "Filename glob like '*.ts'."}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "glob",
        "description": f"Find files by glob relative to root (max {MAX_GLOB_MATCHES}). '**/*.ext' recurses.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"}}, "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "prior_qa",
        "description": "Retrieve previous Q&A about THIS repo from shared memory.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}}, "required": ["query"]}}},
]


def dispatch(name: str, args: dict, root: Path, app: str) -> str:
    try:
        if name == "list_dir":
            return tool_list_dir(root, args["path"])
        if name == "read_file":
            return tool_read_file(root, args["path"])
        if name == "grep":
            return tool_grep(root, args["pattern"], args.get("path", "."), args.get("glob"))
        if name == "glob":
            return tool_glob(root, args["pattern"])
        if name == "prior_qa":
            return tool_prior_qa(args["query"], app)
        return f"ERROR: unknown tool {name}"
    except Exception as e:  # noqa: BLE001
        return f"ERROR: {e}"


# ---------- Ollama ----------

def call_ollama(messages: list[dict]) -> dict:
    body = json.dumps({
        "model": MODEL,
        "messages": messages,
        "tools": TOOLS,
        "stream": False,
        "temperature": 0.2,
        "options": {"num_ctx": NUM_CTX},
    }).encode("utf-8")
    req = urllib.request.Request(
        OLLAMA_URL, data=body,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read())


# ---------- agent loop ----------

def answer(question: str, root: Path, app: str, verbose: bool = False) -> str:
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"Repository root: {root}\n"
            f"App name (memory namespace): {app}\n\n"
            f"Question:\n{question}"
        )},
    ]
    for turn in range(1, MAX_TURNS + 1):
        try:
            resp = call_ollama(messages)
        except urllib.error.URLError as e:
            return f"ERROR: cannot reach Ollama at {OLLAMA_URL}: {e}"
        except Exception as e:  # noqa: BLE001
            return f"ERROR: Ollama call failed: {e}"

        try:
            msg = resp["choices"][0]["message"]
        except (KeyError, IndexError):
            return f"ERROR: unexpected Ollama response: {resp}"
        messages.append(msg)

        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return msg.get("content") or "(empty response)"

        for tc in tool_calls:
            fn = tc.get("function", {}).get("name", "")
            raw_args = tc.get("function", {}).get("arguments", "{}")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                args = {}
            if verbose:
                print(f"[turn {turn}] {fn}({json.dumps(args)[:120]})", file=sys.stderr)
            result = dispatch(fn, args, root, app)
            if len(result) > MAX_TOOL_OUTPUT:
                result = result[:MAX_TOOL_OUTPUT] + "\n[... output truncated ...]"
            messages.append({
                "role": "tool", "tool_call_id": tc.get("id", ""), "content": result,
            })
    return "ERROR: max turns reached without final answer"


def main() -> None:
    p = argparse.ArgumentParser(
        description="codebase-qa: ask any repo a question via a local LLM."
    )
    p.add_argument("question", help="What you want to know about the repo.")
    p.add_argument("--repo", default=".", help="Repo root (default: cwd).")
    p.add_argument("--app", default=None,
                   help="App name used as memory namespace (default: repo dir name).")
    p.add_argument("--no-memory", action="store_true",
                   help="Don't save this Q&A to MongoDB.")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    root = Path(args.repo).resolve()
    if not root.is_dir():
        print(f"ERROR: {root} is not a directory", file=sys.stderr)
        sys.exit(2)
    app = args.app or root.name

    result = answer(args.question, root, app, args.verbose)
    print(result)

    if not args.no_memory and not result.startswith("ERROR"):
        try:
            _save_qa(args.question, result, app)
            print("\n[Q&A saved to MongoDB]", file=sys.stderr)
        except RuntimeError as e:
            print(f"\n[Q&A not saved — {e}]", file=sys.stderr)


if __name__ == "__main__":
    main()
