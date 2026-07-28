from __future__ import annotations

from pathlib import Path

import pytest

from codex_multiprovider.config import Config
from codex_multiprovider.credential import main


def test_core_auth_helper_emits_only_the_requested_credential(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(tmp_path / "state"))
    Config(
        real_codex="/bin/true",
        openrouter_credential_command="/usr/bin/printf synthetic-secret",
    ).save()
    assert main(["get"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "synthetic-secret\n"
    assert captured.err == ""


def test_core_auth_helper_rejects_unknown_operations(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["put"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "expects exactly" in captured.err
