import re as _re
from pathlib import Path

from app.core.config import CHUNK_TARGET_CHARS, CHUNK_MAX_CHARS, MAX_FILE_CHARS
from app.core.constants import JS_TS_EXTENSIONS, JAVA_EXTENSIONS, KOTLIN_EXTENSIONS
from app.operations.import_extractor import ImportExtractor

_import_extractor = ImportExtractor()

# Patterns that mark a line as auto-generated boilerplate to be dropped.
_BOILERPLATE_PATTERNS: tuple = (
    _re.compile(r"//\s*This file is auto.?generated", _re.IGNORECASE),
    _re.compile(r"//\s*DO NOT EDIT", _re.IGNORECASE),
    _re.compile(r"//\s*@generated"),
    _re.compile(r"#\s*This file is auto.?generated", _re.IGNORECASE),
    _re.compile(r"#\s*DO NOT EDIT", _re.IGNORECASE),
)

# A line is considered minified if it has no whitespace and exceeds this length.
_MINIFIED_LINE_LENGTH: int = 500


class FilePreparator:
    """Read, clean, chunk, and extract imports from a source file.

    All heavy processing happens here in Python so the raw file content
    never enters the agent's conversation context.
    """

    def prepare(self, file_path: str, repo_dir: str) -> dict:
        """Return cleaned chunks + import metadata for one file.

        Returns on success:
            {
                "chunks": [{"chunk_index": int, "chunk_text": str}, ...],
                "imports": {"imports": [...], "importantDependencies": [...]},
                "line_count": int,
                "was_cleaned": bool,
            }
        Returns on error:
            {"error": str}
        """
        abs_path = Path(repo_dir) / file_path
        try:
            source = abs_path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return {"error": f"File not found: {file_path}"}
        except Exception as exc:
            return {"error": str(exc)}

        if len(source) > MAX_FILE_CHARS:
            return {"error": f"File too large ({len(source)} chars > {MAX_FILE_CHARS}), skipping"}

        cleaned, was_cleaned = self._clean(source)
        chunks = self._chunk(file_path, cleaned)
        imports = _import_extractor.extract(file_path, cleaned)

        return {
            "chunks": chunks,
            "imports": imports,
            "line_count": source.count("\n") + 1,
            "was_cleaned": was_cleaned,
        }

    # ------------------------------------------------------------------
    # Cleaning
    # ------------------------------------------------------------------

    @staticmethod
    def _clean(source: str) -> tuple[str, bool]:
        """Strip boilerplate and minified lines. Returns (cleaned_source, was_changed)."""
        lines = source.splitlines()
        kept = []
        removed = 0

        for line in lines:
            # Drop auto-generated / do-not-edit marker lines
            if any(pat.search(line) for pat in _BOILERPLATE_PATTERNS):
                removed += 1
                continue
            # Drop lines that look minified (no whitespace, very long)
            stripped = line.strip()
            if len(stripped) > _MINIFIED_LINE_LENGTH and " " not in stripped:
                removed += 1
                continue
            kept.append(line)

        cleaned = "\n".join(kept)
        return cleaned, removed > 0

    # ------------------------------------------------------------------
    # Chunking
    # ------------------------------------------------------------------

    def _chunk(self, file_path: str, source: str) -> list[dict]:
        """Split source into semantic chunks of roughly CHUNK_TARGET_CHARS each."""
        ext = Path(file_path).suffix.lower()

        if ext in {".md", ".mdx", ".rst", ".txt"}:
            raw_chunks = self._chunk_by_headings(source)
        elif ext in JS_TS_EXTENSIONS or ext in JAVA_EXTENSIONS or ext in KOTLIN_EXTENSIONS or ext == ".py":
            raw_chunks = self._chunk_by_toplevel_blocks(source)
        else:
            raw_chunks = self._chunk_by_size(source)

        return [
            {"chunk_index": i, "chunk_text": text.strip()}
            for i, text in enumerate(raw_chunks)
            if text.strip()
        ]

    @staticmethod
    def _chunk_by_headings(source: str) -> list[str]:
        """Split Markdown/RST on top-level headings (## or ###)."""
        sections: list[str] = []
        current: list[str] = []

        for line in source.splitlines():
            if _re.match(r"^#{1,3}\s", line) and current:
                sections.append("\n".join(current))
                current = [line]
            else:
                current.append(line)

        if current:
            sections.append("\n".join(current))

        # Merge sections that are below the target size
        return FilePreparator._merge_small(sections)

    @staticmethod
    def _chunk_by_toplevel_blocks(source: str) -> list[str]:
        """Split on top-level class/function/def boundaries (zero-indent non-blank lines)."""
        block_start = _re.compile(
            r"^(?:(?:export\s+)?(?:default\s+)?(?:abstract\s+)?(?:class|function|const|let|var|def|interface|type|enum)\b"
            r"|public\s+class\b)",
        )
        sections: list[str] = []
        current: list[str] = []

        for line in source.splitlines():
            if block_start.match(line) and current:
                sections.append("\n".join(current))
                current = [line]
            else:
                current.append(line)

        if current:
            sections.append("\n".join(current))

        return FilePreparator._merge_small(sections)

    @staticmethod
    def _chunk_by_size(source: str) -> list[str]:
        """Naive fixed-size chunking for unsupported file types."""
        chunks = []
        start = 0
        while start < len(source):
            end = start + CHUNK_MAX_CHARS
            if end < len(source):
                # Walk back to the last newline to avoid mid-line splits.
                # rfind returns -1 when no newline exists in the window;
                # fall through to the hard cut to guarantee progress.
                newline = source.rfind("\n", start, end)
                if newline > start:
                    end = newline
            chunks.append(source[start:end])
            start = end  # end is always > start, so the loop always advances
        return chunks

    @staticmethod
    def _merge_small(sections: list[str]) -> list[str]:
        """Merge sections smaller than CHUNK_TARGET_CHARS; flush at CHUNK_MAX_CHARS.

        A section that is already larger than CHUNK_MAX_CHARS is subdivided with
        _chunk_by_size so no output chunk ever exceeds the hard ceiling.
        """
        merged: list[str] = []
        acc: list[str] = []
        acc_len = 0

        for section in sections:
            sec_len = len(section)

            # A single oversized section is subdivided before it can enter acc.
            if sec_len > CHUNK_MAX_CHARS:
                if acc:
                    merged.append("\n\n".join(acc))
                    acc = []
                    acc_len = 0
                merged.extend(FilePreparator._chunk_by_size(section))
                continue

            # Flush acc when adding this section would exceed the target window.
            if acc_len + sec_len > CHUNK_TARGET_CHARS and acc:
                merged.append("\n\n".join(acc))
                acc = []
                acc_len = 0

            acc.append(section)
            acc_len += sec_len

        if acc:
            merged.append("\n\n".join(acc))

        return merged
