from __future__ import annotations

import pytest

from codex_multiprovider import processes


def test_orphan_detection_is_read_only_and_exact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_codex = "/Applications/ChatGPT.app/Contents/Resources/codex"
    table = """\
100 1 100 /Applications/ChatGPT.app/Contents/MacOS/ChatGPT
101 100 100 /venv/bin/python -m codex_multiprovider.mux app-server
102 101 102 /Applications/ChatGPT.app/Contents/Resources/codex app-server
200 1 100 /Applications/ChatGPT.app/Contents/Resources/codex_chronicle
201 1 201 /Applications/ChatGPT.app/Contents/Resources/codex app-server
202 1 202 /venv/bin/python -m codex_multiprovider.mux app-server
203 1 203 /opt/node /tmp/state/runtime/worker/claude_worker.mjs
204 1 204 /Applications/Other.app/Contents/Resources/codex app-server
"""
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", "/tmp/state")
    stale = processes.stale_desktop_processes(
        table,
        real_codex=real_codex,
        current_pid=-1,
    )

    assert tuple(row.pid for row in stale) == (200, 201, 202, 203)
