from __future__ import annotations

import json
from pathlib import Path

import pytest

from codex_multiprovider.cli import main, parser


def test_json_flag_is_accepted_before_or_after_command(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(tmp_path / "state"))
    assert main(["--json", "config", "show"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert "openrouter_credential_command_configured" in first
    assert main(["config", "show", "--json"]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second == first


def test_restart_desktop_requires_an_explicit_flag() -> None:
    passive = parser().parse_args(["accounts", "watch", "--once"])
    active = parser().parse_args(["accounts", "watch", "--once", "--restart-desktop"])
    assert passive.restart_desktop is False
    assert active.restart_desktop is True


def test_detached_luna_worker_command_is_not_exposed() -> None:
    with pytest.raises(SystemExit):
        parser().parse_args(["worker", "luna", "status", "--cwd", "."])
