"""Kill in-flight bash from the registry (UI Stop button path)."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path

from tools.bash_tool import BashTool
from tools.tool_registry import ToolCall


def test_bash_user_kill_requests_stop():
    root = Path(tempfile.mkdtemp())
    tool = BashTool(root)
    sid = "session-test"
    tcid = "tc-bash-1"
    cmd = f'"{sys.executable}" -c "import time; time.sleep(60)"'
    call = ToolCall(
        tcid,
        "bash",
        {"command": cmd, "session_id": sid, "tool_call_id": tcid, "timeout": 120},
    )
    out: dict = {}

    def _run() -> None:
        out["result"] = tool.run(call)

    th = threading.Thread(target=_run, daemon=True)
    th.start()
    time.sleep(0.6)
    from tools import bash_registry as bash_reg

    killed = bash_reg.request_kill(sid, tcid)
    assert tcid in killed
    th.join(timeout=20)
    assert not th.is_alive()
    r = out.get("result")
    assert r is not None
    assert r.metadata.get("user_killed") is True
    assert r.is_error is False
    assert "Forge UI" in r.content or "stopped" in r.content.lower()
