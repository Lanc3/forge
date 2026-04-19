"""
SessionStore — SQLite-backed session persistence.

Layout: one SQLite database per project at `<project_root>/.forge/sessions.db`.
Keeping it per-project (rather than in the user's home directory) means:
  1. Sessions move with the project — copy the folder, keep the history.
  2. `.gitignore`-ing `.forge/` is the user's one-stop privacy switch.
  3. Different projects can freely reuse session UUIDs without collisions.

API (backward-compatible with the prior in-memory store):
    get(session_id, project_root=None) -> Session | None
    save(session) -> None
    list_sessions(project_root=None) -> list[dict]

The `project_root` argument is optional on `get`: callers that know it pass
it (WebSocket handler does), and we route the lookup to the right DB. Without
it, we fall back to an in-memory cache of recently-touched sessions — enough
to keep the unit-test and REST surfaces working unchanged.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Iterable

from agent.agent_loop import Session, Message, Role, TodoItem
from agent.modes import Mode


# ---------------------------------------------------------------------------
# Schema + helpers
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id          TEXT PRIMARY KEY,
    title               TEXT NOT NULL DEFAULT '',
    mode                TEXT NOT NULL DEFAULT 'agent',
    profile_name        TEXT NOT NULL DEFAULT 'gemma4_coder',
    summary_message_id  TEXT,
    total_input_tokens  INTEGER NOT NULL DEFAULT 0,
    total_output_tokens INTEGER NOT NULL DEFAULT 0,
    calib_chars_per_token REAL NOT NULL DEFAULT 4.0,
    created_at          REAL NOT NULL,
    updated_at          REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    session_id       TEXT NOT NULL,
    ord              INTEGER NOT NULL,
    message_id       TEXT NOT NULL,
    role             TEXT NOT NULL,
    content          TEXT NOT NULL,
    tool_calls_json  TEXT NOT NULL DEFAULT '[]',
    tool_results_json TEXT NOT NULL DEFAULT '[]',
    created_at       REAL NOT NULL,
    PRIMARY KEY (session_id, ord)
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);

CREATE TABLE IF NOT EXISTS todos (
    session_id TEXT NOT NULL,
    todo_id    TEXT NOT NULL,
    content    TEXT NOT NULL,
    status     TEXT NOT NULL,
    PRIMARY KEY (session_id, todo_id)
);

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);
"""

_CURRENT_SCHEMA_VERSION = 1


def _db_path(project_root: Path) -> Path:
    return Path(project_root) / ".forge" / "sessions.db"


def _ensure_schema(db: Path) -> None:
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db))
    try:
        conn.executescript(_SCHEMA)
        row = conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        if row is None:
            conn.execute("INSERT INTO schema_version(version) VALUES (?)",
                         (_CURRENT_SCHEMA_VERSION,))
        conn.commit()
    finally:
        conn.close()


def _connect(project_root: Path) -> sqlite3.Connection:
    db = _db_path(project_root)
    _ensure_schema(db)
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    return conn


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------

def _message_to_row(session_id: str, ord_: int, m: Message) -> tuple:
    return (
        session_id, ord_, m.message_id, m.role.value, m.content,
        json.dumps(m.tool_calls, ensure_ascii=False),
        json.dumps(m.tool_results, ensure_ascii=False),
        m.created_at,
    )


def _row_to_message(row: sqlite3.Row) -> Message:
    msg = Message(
        role=Role(row["role"]),
        content=row["content"],
        tool_calls=json.loads(row["tool_calls_json"] or "[]"),
        tool_results=json.loads(row["tool_results_json"] or "[]"),
        message_id=row["message_id"],
    )
    # Message is a dataclass with default_factory timestamps; preserve original.
    msg.created_at = row["created_at"]
    return msg


# ---------------------------------------------------------------------------
# SessionStore
# ---------------------------------------------------------------------------

class SessionStore:
    """
    SQLite-backed session persistence, one DB per project.

    Keeps a small in-memory cache keyed by session_id so repeat-access within
    the same turn doesn't round-trip to disk. The cache is a convenience, not
    the source of truth — every `save()` writes through to SQLite.
    """

    def __init__(self) -> None:
        self._cache: dict[str, Session] = {}
        # Remember which project each cached session came from so we can
        # persist it correctly even if the caller skips project_root.
        self._session_project: dict[str, Path] = {}

    # --- retrieval -----------------------------------------------------

    def get(self, session_id: str, project_root: Path | None = None) -> Session | None:
        """
        Return the Session if present — checking cache first, then SQLite.
        When `project_root` is None we can only satisfy the request from
        cache; the caller in our WS handler always has project_root, so
        this stays correct in production.
        """
        cached = self._cache.get(session_id)
        if cached is not None:
            return cached
        if project_root is None:
            return None

        db = _db_path(Path(project_root))
        if not db.is_file():
            return None

        conn = _connect(Path(project_root))
        try:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if row is None:
                return None

            msg_rows = conn.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY ord ASC",
                (session_id,),
            ).fetchall()
            todo_rows = conn.execute(
                "SELECT todo_id, content, status FROM todos WHERE session_id = ?",
                (session_id,),
            ).fetchall()
        finally:
            conn.close()

        session = Session(
            session_id=session_id,
            project_root=Path(project_root),
            history=[_row_to_message(r) for r in msg_rows],
            summary_message_id=row["summary_message_id"] or None,
            total_input_tokens=int(row["total_input_tokens"] or 0),
            total_output_tokens=int(row["total_output_tokens"] or 0),
            created_at=float(row["created_at"]),
            mode=Mode(row["mode"]),
            profile_name=row["profile_name"] or "gemma4_coder",
            todos=[TodoItem(id=t["todo_id"], content=t["content"], status=t["status"])
                   for t in todo_rows],
            title=row["title"] or "",
            calib_chars_per_token=float(row["calib_chars_per_token"] or 4.0),
        )
        self._cache[session_id] = session
        self._session_project[session_id] = Path(project_root)
        return session

    # --- persistence ---------------------------------------------------

    def save(self, session: Session) -> None:
        """
        Write the entire session state to SQLite in a single transaction.
        Message/todo tables are rewritten wholesale — simple and bulletproof
        for the short histories Forge works with. If this ever becomes hot
        we can switch to incremental appends without changing callers.
        """
        pr = Path(session.project_root)
        self._cache[session.session_id] = session
        self._session_project[session.session_id] = pr

        conn = _connect(pr)
        try:
            now = time.time()
            with conn:
                conn.execute("""
                    INSERT INTO sessions(
                        session_id, title, mode, profile_name, summary_message_id,
                        total_input_tokens, total_output_tokens,
                        calib_chars_per_token, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        title = excluded.title,
                        mode = excluded.mode,
                        profile_name = excluded.profile_name,
                        summary_message_id = excluded.summary_message_id,
                        total_input_tokens = excluded.total_input_tokens,
                        total_output_tokens = excluded.total_output_tokens,
                        calib_chars_per_token = excluded.calib_chars_per_token,
                        updated_at = excluded.updated_at
                """, (
                    session.session_id, session.title, session.mode.value,
                    session.profile_name, session.summary_message_id,
                    session.total_input_tokens, session.total_output_tokens,
                    float(getattr(session, "calib_chars_per_token", 4.0) or 4.0),
                    session.created_at, now,
                ))

                conn.execute("DELETE FROM messages WHERE session_id = ?",
                             (session.session_id,))
                conn.executemany(
                    """INSERT INTO messages(
                           session_id, ord, message_id, role, content,
                           tool_calls_json, tool_results_json, created_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    [_message_to_row(session.session_id, i, m)
                     for i, m in enumerate(session.history)],
                )

                conn.execute("DELETE FROM todos WHERE session_id = ?",
                             (session.session_id,))
                conn.executemany(
                    """INSERT INTO todos(session_id, todo_id, content, status)
                       VALUES (?, ?, ?, ?)""",
                    [(session.session_id, t.id, t.content, t.status)
                     for t in session.todos],
                )
        finally:
            conn.close()

    # --- listing -------------------------------------------------------

    def list_sessions(self, project_root: Path | None = None) -> list[dict]:
        """
        Return metadata for all sessions in the given project's DB. Without
        a project_root we return the cached sessions only, mirroring the old
        in-memory behavior — used by the REST endpoint which doesn't pass
        project context today.
        """
        if project_root is None:
            return [self._meta_from_session(s) for s in self._cache.values()]

        db = _db_path(Path(project_root))
        if not db.is_file():
            return []

        conn = _connect(Path(project_root))
        try:
            rows = conn.execute("""
                SELECT s.session_id, s.title, s.created_at, s.updated_at,
                       s.total_input_tokens, s.total_output_tokens,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.session_id) AS msgs
                FROM sessions s
                ORDER BY s.updated_at DESC
            """).fetchall()
        finally:
            conn.close()

        return [dict(
            session_id=r["session_id"],
            title=r["title"] or "",
            message_count=int(r["msgs"] or 0),
            input_tokens=int(r["total_input_tokens"] or 0),
            output_tokens=int(r["total_output_tokens"] or 0),
            created_at=float(r["created_at"]),
            updated_at=float(r["updated_at"]),
        ) for r in rows]

    @staticmethod
    def _meta_from_session(s: Session) -> dict:
        return dict(
            session_id=s.session_id,
            title=s.title,
            message_count=len(s.history),
            input_tokens=s.total_input_tokens,
            output_tokens=s.total_output_tokens,
            created_at=s.created_at,
        )

    # --- deletion (used by REST) ---------------------------------------

    def delete(self, session_id: str, project_root: Path | None = None) -> bool:
        project = project_root or self._session_project.get(session_id)
        self._cache.pop(session_id, None)
        self._session_project.pop(session_id, None)
        if project is None:
            return False
        conn = _connect(Path(project))
        try:
            with conn:
                cur = conn.execute("DELETE FROM sessions WHERE session_id = ?",
                                   (session_id,))
                conn.execute("DELETE FROM messages WHERE session_id = ?",
                             (session_id,))
                conn.execute("DELETE FROM todos WHERE session_id = ?",
                             (session_id,))
            return cur.rowcount > 0
        finally:
            conn.close()


_singleton: SessionStore | None = None


def get_session_store() -> SessionStore:
    global _singleton
    if _singleton is None:
        _singleton = SessionStore()
    return _singleton
