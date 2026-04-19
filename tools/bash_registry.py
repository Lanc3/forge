"""
Track in-flight bash subprocesses so the UI can request an early kill
(dev servers, long installs) without cancelling the whole agent turn.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

_lock = threading.Lock()
_runs: dict[tuple[str, str], "BashRun"] = {}


@dataclass
class BashRun:
    session_id: str
    tool_call_id: str
    command: str
    kill_requested: threading.Event = field(default_factory=threading.Event)


def register(session_id: str, tool_call_id: str, command: str) -> BashRun:
    br = BashRun(session_id=session_id, tool_call_id=tool_call_id, command=command)
    with _lock:
        _runs[(session_id, tool_call_id)] = br
    return br


def unregister(session_id: str, tool_call_id: str) -> None:
    with _lock:
        _runs.pop((session_id, tool_call_id), None)


def request_kill(session_id: str, tool_call_id: str | None) -> list[str]:
    """Signal kill for one bash (by tool_call_id) or all for session. Returns killed ids."""
    with _lock:
        if tool_call_id:
            key = (session_id, tool_call_id)
            br = _runs.get(key)
            if br:
                br.kill_requested.set()
                return [tool_call_id]
            return []
        ids: list[str] = []
        for (sid, tcid), br in list(_runs.items()):
            if sid == session_id:
                br.kill_requested.set()
                ids.append(tcid)
        return ids


def is_kill_requested(session_id: str, tool_call_id: str) -> bool:
    with _lock:
        br = _runs.get((session_id, tool_call_id))
        return bool(br and br.kill_requested.is_set())
