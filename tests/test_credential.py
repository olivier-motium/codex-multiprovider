from __future__ import annotations

import json
import stat
import subprocess
from pathlib import Path

import pytest

from codex_multiprovider.cli import main as cli_main
from codex_multiprovider.config import Config
from codex_multiprovider.credential import main as credential_main
from codex_multiprovider.paths import config_path


def test_openrouter_key_is_private_redacted_and_read_directly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(tmp_path / "state"))
    secret = "synthetic-secret"
    Config(real_codex="/bin/true", openrouter_api_key=secret).save()

    def external_command_must_not_run(*_args: object, **_kwargs: object) -> None:
        pytest.fail("direct config credential retrieval must not execute a command")

    monkeypatch.setattr(subprocess, "run", external_command_must_not_run)

    assert stat.S_IMODE(config_path().stat().st_mode) == 0o600
    assert cli_main(["--json", "config", "show"]) == 0
    public = capsys.readouterr().out
    assert "openrouter_api_key_configured" in public
    assert secret not in json.dumps(json.loads(public))

    assert credential_main(["get"]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"{secret}\n"
    assert captured.err == ""


def test_core_auth_helper_rejects_unknown_operations(capsys: pytest.CaptureFixture[str]) -> None:
    assert credential_main(["put"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "expects exactly" in captured.err
