from __future__ import annotations

import signal
import subprocess

import pytest

from codex_multiprovider import processes


def test_reaper_targets_only_exact_pid_one_runtime_orphans(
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
    monkeypatch.setattr(
        processes.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, stdout=table),
    )
    signals: list[tuple[str, int, signal.Signals]] = []
    monkeypatch.setattr(
        processes.os,
        "kill",
        lambda pid, sig: signals.append(("pid", pid, sig))
        if sig != 0
        else (_ for _ in ()).throw(ProcessLookupError()),
    )
    monkeypatch.setattr(
        processes.os,
        "killpg",
        lambda pgid, sig: signals.append(("pgid", pgid, sig)),
    )

    assert processes.reap_stale_desktop_processes(real_codex) == (200, 201, 202, 203)
    assert signals == [
        ("pid", 200, signal.SIGTERM),
        ("pid", 201, signal.SIGTERM),
        ("pgid", 202, signal.SIGTERM),
        ("pgid", 203, signal.SIGTERM),
    ]
