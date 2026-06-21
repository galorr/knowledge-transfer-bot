import logging
import re as _re
from pathlib import Path

import tree_sitter_typescript as _ts_ts
import tree_sitter_python as _ts_py
import tree_sitter_java as _ts_java
from tree_sitter import Language, Parser as _TSParser

from app.core.constants import (
    IMPORT_BLOCKLIST,
    MONOREPO_IMPORT_PREFIXES,
    CROSS_MODULE_RELATIVE_PREFIX,
    JS_TS_EXTENSIONS,
    TS_ONLY_EXTENSIONS,
    JS_ONLY_EXTENSIONS,
    JAVA_EXTENSIONS,
    KOTLIN_EXTENSIONS,
    IMPORTANCE_HIGH,
    IMPORTANCE_NORMAL,
    TS_NODE_IMPORT_STATEMENT,
    TS_NODE_CALL_EXPRESSION,
    TS_NODE_IMPORT_FROM_STATEMENT,
    TS_NODE_IMPORT_DECLARATION,
    TS_NODE_STRING,
    TS_NODE_IDENTIFIER,
    TS_NODE_ARGUMENTS,
    TS_NODE_IMPORT_CLAUSE,
    TS_NODE_NAMED_IMPORTS,
    TS_NODE_DOTTED_NAME,
    TS_NODE_ALIASED_IMPORT,
    TS_NODE_SCOPED_IDENTIFIER,
    TS_NODE_INTERPRETED_STRING_LITERAL,
)

_log = logging.getLogger(__name__)


class ImportExtractor:
    """Extract and rank imports from source files using Tree-sitter AST parsing."""

    _parsers: dict = {}  # extension -> Parser | None, populated lazily

    @classmethod
    def _get_parser(cls, extension: str):
        if extension in cls._parsers:
            return cls._parsers[extension]

        lang_obj = None
        try:
            if extension in TS_ONLY_EXTENSIONS:
                lang_obj = Language(_ts_ts.language_tsx())
            elif extension in JS_ONLY_EXTENSIONS:
                lang_obj = Language(_ts_ts.language_javascript())
            elif extension == ".py":
                lang_obj = Language(_ts_py.language())
            elif extension in JAVA_EXTENSIONS:
                lang_obj = Language(_ts_java.language())
            # KOTLIN_EXTENSIONS intentionally excluded — tree-sitter-java does not parse Kotlin
        except Exception:
            pass

        parser = _TSParser(lang_obj) if lang_obj is not None else None
        cls._parsers[extension] = parser
        return parser

    def extract(self, file_path: str, source_code: str) -> dict:
        """Parse source_code and return ranked imports plus importantDependencies list.

        Returns:
            {
                "imports": [{"source", "symbols", "usage_count", "importance"}, ...],
                "importantDependencies": [...],  # ordered by usage_count descending
            }
        """
        ext = Path(file_path).suffix.lower()
        parser = self._get_parser(ext)

        try:
            raw_imports = (
                self._parse_with_tree_sitter(parser, ext, source_code)
                if parser is not None
                else self._parse_with_regex(ext, source_code)
            )
        except Exception as exc:
            _log.warning("ImportExtractor: tree-sitter failed for %s, falling back to regex: %s", ext, exc)
            raw_imports = self._parse_with_regex(ext, source_code)

        # Count symbol usages only in the file body (after import declarations)
        # so the import line itself doesn't inflate every count by 1.
        body = self._body_source(ext, source_code)

        ranked = []
        important_deps: list[tuple[str, int]] = []  # (source, usage_count)

        for imp in raw_imports:
            source_module = imp.get("source", "")
            if not source_module:
                continue

            base = source_module.lstrip("./").split("/")[0].split(".")[0]
            if base in IMPORT_BLOCKLIST or source_module in IMPORT_BLOCKLIST:
                continue

            is_internal = source_module.startswith(MONOREPO_IMPORT_PREFIXES) or (
                source_module.startswith(CROSS_MODULE_RELATIVE_PREFIX)
            )

            symbols = imp.get("symbols", [])
            usage_count = sum(
                len(_re.findall(r"\b" + _re.escape(sym) + r"\b", body))
                for sym in symbols
                if sym and sym != "*"
            )

            ranked.append({
                "source": source_module,
                "symbols": symbols,
                "usage_count": usage_count,
                "importance": IMPORTANCE_HIGH if is_internal else IMPORTANCE_NORMAL,
            })
            if is_internal:
                important_deps.append((source_module, usage_count))

        ranked.sort(key=lambda x: (0 if x["importance"] == IMPORTANCE_HIGH else 1, -x["usage_count"]))

        # Preserve the same usage-count ordering for the flat dependency list.
        important_deps.sort(key=lambda t: -t[1])

        return {
            "imports": ranked,
            "importantDependencies": [src for src, _ in important_deps],
        }

    # ------------------------------------------------------------------
    # Tree-sitter parsing
    # ------------------------------------------------------------------

    def _parse_with_tree_sitter(self, parser, ext: str, source_code: str) -> list:
        tree = parser.parse(source_code.encode("utf-8"))
        root = tree.root_node
        if ext in JS_TS_EXTENSIONS:
            return self._extract_js_ts_imports(root, source_code)
        if ext == ".py":
            return self._extract_python_imports(root, source_code)
        if ext in JAVA_EXTENSIONS:
            return self._extract_java_imports(root, source_code)
        return []

    @staticmethod
    def _walk(node):
        yield node
        for child in node.children:
            yield from ImportExtractor._walk(child)

    @staticmethod
    def _node_text(node, source: str) -> str:
        return source[node.start_byte:node.end_byte]

    def _extract_js_ts_imports(self, root, source: str) -> list:
        results = []
        for node in self._walk(root):
            if node.type == TS_NODE_IMPORT_STATEMENT:
                src_node = next((c for c in node.children if c.type == TS_NODE_STRING), None)
                if src_node is None:
                    continue
                module_path = self._node_text(src_node, source).strip("'\"")
                symbols = []
                for child in node.children:
                    if child.type in (TS_NODE_IMPORT_CLAUSE, TS_NODE_NAMED_IMPORTS):
                        for sym in self._walk(child):
                            if sym.type == TS_NODE_IDENTIFIER:
                                symbols.append(self._node_text(sym, source))
                results.append({"source": module_path, "symbols": symbols})
            elif node.type == TS_NODE_CALL_EXPRESSION:
                fn = next((c for c in node.children if c.type == TS_NODE_IDENTIFIER), None)
                args = next((c for c in node.children if c.type == TS_NODE_ARGUMENTS), None)
                if fn and self._node_text(fn, source) == "require" and args:
                    str_node = next((c for c in args.children if c.type == TS_NODE_STRING), None)
                    if str_node:
                        module_path = self._node_text(str_node, source).strip("'\"")
                        results.append({"source": module_path, "symbols": []})
        return results

    def _extract_python_imports(self, root, source: str) -> list:
        results = []
        for node in self._walk(root):
            if node.type == TS_NODE_IMPORT_STATEMENT:
                for child in node.children:
                    if child.type in (TS_NODE_DOTTED_NAME, TS_NODE_ALIASED_IMPORT):
                        name = self._node_text(child, source).split(" as ")[0].strip()
                        results.append({"source": name, "symbols": [name.split(".")[-1]]})
            elif node.type == TS_NODE_IMPORT_FROM_STATEMENT:
                module_node = next((c for c in node.children if c.type == TS_NODE_DOTTED_NAME), None)
                if module_node is None:
                    continue
                module_path = self._node_text(module_node, source)
                symbols = [
                    self._node_text(c, source).split(" as ")[0].strip()
                    for c in node.children
                    if c.type in (TS_NODE_IDENTIFIER, TS_NODE_ALIASED_IMPORT)
                ]
                results.append({"source": module_path, "symbols": symbols})
        return results

    def _extract_java_imports(self, root, source: str) -> list:
        results = []
        for node in self._walk(root):
            if node.type == TS_NODE_IMPORT_DECLARATION:
                name_node = next(
                    (c for c in node.children if c.type in (TS_NODE_SCOPED_IDENTIFIER, TS_NODE_IDENTIFIER)),
                    None,
                )
                if name_node:
                    module_path = self._node_text(name_node, source)
                    results.append({"source": module_path, "symbols": [module_path.split(".")[-1]]})
        return results

    # ------------------------------------------------------------------
    # Regex fallback + body extraction
    # ------------------------------------------------------------------

    @staticmethod
    def _body_source(ext: str, source_code: str) -> str:
        """Return source_code with import declarations stripped out.

        Counting symbol occurrences only in the body (not on the import lines
        themselves) gives accurate usage frequency as a ranking signal.
        """
        if ext in JS_TS_EXTENSIONS:
            # Remove import statements (including multi-line) and require() assignment lines.
            # re.DOTALL makes [^;]* cross newlines so multi-line imports are fully stripped.
            stripped = _re.sub(
                r"^(?:import\b[^;]*;?|(?:const|let|var)\s+\S+\s*=\s*require\([^)]+\);?)\s*$",
                "",
                source_code,
                flags=_re.MULTILINE | _re.DOTALL,
            )
        elif ext == ".py":
            stripped = _re.sub(
                r"^(?:import\s+\S+|from\s+\S+\s+import\s+[^\n]+)\s*$",
                "",
                source_code,
                flags=_re.MULTILINE,
            )
        elif ext in JAVA_EXTENSIONS:
            stripped = _re.sub(
                r"^import\s+[\w.]+(?:\.\*)?\s*;\s*$",
                "",
                source_code,
                flags=_re.MULTILINE,
            )
        else:
            stripped = source_code
        return stripped

    @staticmethod
    def _parse_with_regex(ext: str, source_code: str) -> list:
        results = []
        if ext in JS_TS_EXTENSIONS:
            for m in _re.finditer(
                r"""(?:import\s+.*?from\s+|require\()['"]([^'"]+)['"]""", source_code
            ):
                results.append({"source": m.group(1), "symbols": []})
        elif ext == ".py":
            for m in _re.finditer(
                r"^(?:from\s+([\w.]+)\s+import|import\s+([\w.,\s]+))",
                source_code,
                _re.MULTILINE,
            ):
                module = (m.group(1) or m.group(2).split(",")[0]).strip()
                results.append({"source": module, "symbols": []})
        return results
