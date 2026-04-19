"""
MemPalace — persistent codebase memory store.

Scope: codebase facts only ("AuthService lives in src/auth/auth_service.py").
NOT: preferences, ephemeral session state, or episodic memory.

Storage: SQLite per-project (.forge/memory.db).
Injection: PromptAssembler pulls all facts and prepends them to the system prompt.

Design principle — keep it small and high-signal:
- Facts are short key→value pairs
- Agents overwrite stale facts (key is unique)
- If the store grows past MAX_FACTS, oldest untouched facts are evicted
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


MAX_FACTS = 200  # hard cap per project
MAX_VALUE_LEN = 400  # characters per fact value


@dataclass
class Fact:
    key:        str
    value:      str
    category:   str    # e.g. "file_location", "convention", "glossary"
    updated_at: float
    touch_count: int = 1


class MemoryStore:
    """
    Project-local key→value store for codebase facts.
    The key is the natural identifier (e.g. "AuthService" or "db_connection_pattern").
    The value is a short description (what it is, where to find it).
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        conn = self._conn()
        try:
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS facts (
                        key         TEXT PRIMARY KEY,
                        value       TEXT NOT NULL,
                        category    TEXT NOT NULL DEFAULT 'general',
                        updated_at  REAL NOT NULL,
                        touch_count INTEGER NOT NULL DEFAULT 1
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_facts_updated ON facts(updated_at)")
        finally:
            conn.close()

    def upsert(self, key: str, value: str, category: str = "general") -> Fact:
        key   = key.strip()
        value = value.strip()[:MAX_VALUE_LEN]
        if not key or not value:
            raise ValueError("key and value must be non-empty")

        now = time.time()
        conn = self._conn()
        try:
            with conn:
                conn.execute("""
                    INSERT INTO facts (key, value, category, updated_at, touch_count)
                    VALUES (?, ?, ?, ?, 1)
                    ON CONFLICT(key) DO UPDATE SET
                        value       = excluded.value,
                        category    = excluded.category,
                        updated_at  = excluded.updated_at,
                        touch_count = touch_count + 1
                """, (key, value, category, now))
                self._enforce_cap(conn)
        finally:
            conn.close()

        return Fact(key=key, value=value, category=category,
                    updated_at=now, touch_count=1)

    def get(self, key: str) -> Fact | None:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT key, value, category, updated_at, touch_count FROM facts WHERE key = ?",
                (key,),
            ).fetchone()
        finally:
            conn.close()
        if row:
            return Fact(*row)
        return None

    def delete(self, key: str) -> bool:
        conn = self._conn()
        try:
            with conn:
                cursor = conn.execute("DELETE FROM facts WHERE key = ?", (key,))
                return cursor.rowcount > 0
        finally:
            conn.close()

    def all_facts(self) -> list[Fact]:
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT key, value, category, updated_at, touch_count "
                "FROM facts ORDER BY touch_count DESC, updated_at DESC"
            ).fetchall()
        finally:
            conn.close()
        return [Fact(*row) for row in rows]

    def search(self, substring: str) -> list[Fact]:
        """Case-insensitive substring search in both keys and values."""
        pattern = f"%{substring.lower()}%"
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT key, value, category, updated_at, touch_count FROM facts "
                "WHERE LOWER(key) LIKE ? OR LOWER(value) LIKE ? "
                "ORDER BY touch_count DESC",
                (pattern, pattern),
            ).fetchall()
        finally:
            conn.close()
        return [Fact(*row) for row in rows]

    def _enforce_cap(self, conn: sqlite3.Connection) -> None:
        total = conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
        if total <= MAX_FACTS:
            return
        excess = total - MAX_FACTS
        # Evict the least-touched, oldest facts
        conn.execute("""
            DELETE FROM facts WHERE key IN (
                SELECT key FROM facts
                ORDER BY touch_count ASC, updated_at ASC
                LIMIT ?
            )
        """, (excess,))

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))


# ---------------------------------------------------------------------------
# Per-project singleton accessor
# ---------------------------------------------------------------------------

_stores: dict[str, MemoryStore] = {}


def get_memory_store(project_root: Path) -> MemoryStore:
    key = str(project_root.resolve())
    if key not in _stores:
        db = project_root / ".forge" / "memory.db"
        _stores[key] = MemoryStore(db)
    return _stores[key]
