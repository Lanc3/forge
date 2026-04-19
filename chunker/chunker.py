"""
Chunker — splits project files into semantic chunks and stores them.

Strategy:
  - Python/JS/TS/Go: split on function/class boundaries (regex heuristics)
  - All other text files: fixed sliding window (100 lines, 50% overlap)
  - Binary files: skipped
  - Chunks stored in SQLite (chunks.db) with path, start_line, content, token_count
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

# ---------------------------------------------------------------------------
# Chunk dataclass
# ---------------------------------------------------------------------------

@dataclass
class Chunk:
    chunk_id:    str        # "{rel_path}:{start_line}"
    path:        str        # relative to project root
    start_line:  int
    end_line:    int
    content:     str
    token_count: int = 0    # approximated as len(content) // 4
    updated_at:  float = field(default_factory=time.time)

    def __post_init__(self):
        if self.token_count == 0:
            self.token_count = max(1, len(self.content) // 4)


# ---------------------------------------------------------------------------
# Language-aware splitters
# ---------------------------------------------------------------------------

# Regex patterns that mark the START of a new semantic unit
_BOUNDARY_PATTERNS: dict[str, re.Pattern] = {
    ".py":  re.compile(r"^(class |def |async def )", re.MULTILINE),
    ".js":  re.compile(r"^(function |class |const \w+ = (?:async )?(?:function|\() |export )", re.MULTILINE),
    ".ts":  re.compile(r"^(function |class |const \w+ = (?:async )?(?:function|\() |export |interface |type )", re.MULTILINE),
    ".tsx": re.compile(r"^(function |class |const \w+ = |export (?:default )?(?:function|class))", re.MULTILINE),
    ".jsx": re.compile(r"^(function |class |const \w+ = |export )", re.MULTILINE),
    ".go":  re.compile(r"^func ", re.MULTILINE),
    ".rs":  re.compile(r"^(fn |pub fn |impl |struct |enum |trait )", re.MULTILINE),
}

def _rel_posix(path: Path, root: Path) -> str:
    """Relative path using forward slashes, regardless of platform."""
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path).replace("\\", "/")


_WINDOW_SIZE   = 80    # lines per sliding-window chunk
_WINDOW_STRIDE = 40    # lines to advance (50% overlap)
_MAX_CHUNK_TOKENS = 800  # hard cap per chunk (~3200 chars)

# Files to skip entirely
_SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico",
    ".pdf", ".zip", ".tar", ".gz", ".whl", ".egg",
    ".pyc", ".pyo", ".so", ".dll", ".exe", ".bin",
    ".lock",  # package lock files are huge and irrelevant
}
_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".mypy_cache",
    "venv", ".venv", "dist", "build", ".next",
}


def chunk_file(path: Path, rel_path: str) -> list[Chunk]:
    """
    Split a single file into semantic chunks.
    Returns empty list for binary or skipped files.
    """
    if path.suffix.lower() in _SKIP_EXTENSIONS:
        return []

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []

    # Skip binary-looking files
    if "\x00" in text[:2048]:
        return []

    lines = text.splitlines()
    if not lines:
        return []

    pattern = _BOUNDARY_PATTERNS.get(path.suffix.lower())
    if pattern:
        return _semantic_chunks(lines, rel_path, pattern)
    return _window_chunks(lines, rel_path)


def _semantic_chunks(lines: list[str], rel_path: str, pattern: re.Pattern) -> list[Chunk]:
    """Split on function/class boundaries detected by regex."""
    text = "\n".join(lines)
    boundaries = [m.start() for m in pattern.finditer(text)]

    if not boundaries:
        return _window_chunks(lines, rel_path)

    # Convert char offsets → line numbers
    char_to_line: list[int] = []
    for i, line in enumerate(lines):
        char_to_line.extend([i] * (len(line) + 1))  # +1 for newline

    boundary_lines = []
    for b in boundaries:
        idx = min(b, len(char_to_line) - 1)
        boundary_lines.append(char_to_line[idx])

    # Deduplicate and add sentinel
    boundary_lines = sorted(set(boundary_lines))
    boundary_lines.append(len(lines))

    chunks: list[Chunk] = []
    prev = 0
    for bl in boundary_lines:
        if bl <= prev:
            continue
        segment = lines[prev:bl]
        if segment:
            content = "\n".join(segment)
            # Enforce max token cap by splitting large segments
            for sub in _split_to_cap(content, prev):
                chunks.append(Chunk(
                    chunk_id=f"{rel_path}:{sub[0]}",
                    path=rel_path,
                    start_line=sub[0],
                    end_line=sub[1],
                    content=sub[2],
                ))
        prev = bl

    return chunks


def _window_chunks(lines: list[str], rel_path: str) -> list[Chunk]:
    """Fixed sliding window for files without detectable boundaries."""
    chunks = []
    i = 0
    while i < len(lines):
        segment = lines[i: i + _WINDOW_SIZE]
        content = "\n".join(segment)
        chunks.append(Chunk(
            chunk_id=f"{rel_path}:{i+1}",
            path=rel_path,
            start_line=i + 1,
            end_line=i + len(segment),
            content=content,
        ))
        i += _WINDOW_STRIDE
    return chunks


def _split_to_cap(content: str, start_line: int):
    """Split a segment that exceeds _MAX_CHUNK_TOKENS into sub-chunks."""
    lines = content.splitlines()
    i = 0
    while i < len(lines):
        sub = lines[i: i + _WINDOW_SIZE]
        sub_content = "\n".join(sub)
        if len(sub_content) // 4 > _MAX_CHUNK_TOKENS:
            sub = sub[:_WINDOW_SIZE // 2]
            sub_content = "\n".join(sub)
        yield (start_line + i + 1, start_line + i + len(sub), sub_content)
        i += len(sub)


# ---------------------------------------------------------------------------
# ChunkStore — SQLite persistence
# ---------------------------------------------------------------------------

class ChunkStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        conn = self._conn()
        try:
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS chunks (
                        chunk_id    TEXT PRIMARY KEY,
                        path        TEXT NOT NULL,
                        start_line  INTEGER NOT NULL,
                        end_line    INTEGER NOT NULL,
                        content     TEXT NOT NULL,
                        token_count INTEGER NOT NULL,
                        updated_at  REAL NOT NULL
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path)")
        finally:
            conn.close()

    def upsert(self, chunk: Chunk) -> None:
        conn = self._conn()
        try:
            with conn:
                conn.execute("""
                    INSERT OR REPLACE INTO chunks
                        (chunk_id, path, start_line, end_line, content, token_count, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    chunk.chunk_id, chunk.path, chunk.start_line, chunk.end_line,
                    chunk.content, chunk.token_count, chunk.updated_at,
                ))
        finally:
            conn.close()

    def upsert_many(self, chunks: list[Chunk]) -> None:
        if not chunks:
            return
        conn = self._conn()
        try:
            with conn:
                conn.executemany("""
                    INSERT OR REPLACE INTO chunks
                        (chunk_id, path, start_line, end_line, content, token_count, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, [
                    (c.chunk_id, c.path, c.start_line, c.end_line,
                     c.content, c.token_count, c.updated_at)
                    for c in chunks
                ])
        finally:
            conn.close()

    def delete_path(self, rel_path: str) -> None:
        conn = self._conn()
        try:
            with conn:
                conn.execute("DELETE FROM chunks WHERE path = ?", (rel_path,))
        finally:
            conn.close()

    def all_chunks(self) -> list[Chunk]:
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT chunk_id, path, start_line, end_line, content, token_count, updated_at FROM chunks"
            ).fetchall()
        finally:
            conn.close()
        return [Chunk(*row) for row in rows]

    def chunks_for_paths(self, paths: list[str]) -> list[Chunk]:
        if not paths:
            return []
        placeholders = ",".join("?" * len(paths))
        conn = self._conn()
        try:
            rows = conn.execute(
                f"SELECT chunk_id, path, start_line, end_line, content, token_count, updated_at "
                f"FROM chunks WHERE path IN ({placeholders})",
                paths,
            ).fetchall()
        finally:
            conn.close()
        return [Chunk(*row) for row in rows]

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = None
        return conn


# ---------------------------------------------------------------------------
# FileIndexer — walks the project and keeps the ChunkStore current
# ---------------------------------------------------------------------------

class FileIndexer:
    def __init__(self, project_root: Path, store: ChunkStore) -> None:
        self.project_root = project_root
        self.store        = store

    def index_all(self) -> int:
        """Full re-index. Returns total chunks written."""
        total = 0
        for path in self._walk():
            rel = _rel_posix(path, self.project_root)
            chunks = chunk_file(path, rel)
            if chunks:
                self.store.upsert_many(chunks)
                total += len(chunks)
        return total

    def index_file(self, path: Path) -> int:
        rel = _rel_posix(path, self.project_root)
        # Honor .gitignore / .forgeignore when indexing a single file too,
        # so an MCP-driven reindex of an ignored file doesn't silently
        # repopulate it. Cheap — IgnoreSet load hits disk once per call.
        from chunker.ignore import load_ignore_if_enabled
        ignore = load_ignore_if_enabled(self.project_root)
        if ignore and ignore.is_ignored(rel, is_dir=path.is_dir()):
            self.store.delete_path(rel)
            return 0
        chunks = chunk_file(path, rel)
        self.store.delete_path(rel)
        if chunks:
            self.store.upsert_many(chunks)
        return len(chunks)

    def _walk(self) -> Iterator[Path]:
        from chunker.ignore import load_ignore_if_enabled
        ignore = load_ignore_if_enabled(self.project_root)
        for dirpath, dirnames, filenames in __import__("os").walk(self.project_root):
            # Static skip dirs are always pruned (cheap hard-coded short list).
            # .gitignore rules are applied on top when the setting is on.
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            if ignore:
                dirnames[:] = [
                    d for d in dirnames
                    if not ignore.is_ignored(
                        _rel_posix(Path(dirpath) / d, self.project_root),
                        is_dir=True,
                    )
                ]
            for fname in filenames:
                full = Path(dirpath) / fname
                if ignore and ignore.is_ignored(
                    _rel_posix(full, self.project_root), is_dir=False,
                ):
                    continue
                yield full
