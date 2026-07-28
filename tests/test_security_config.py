from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from codex_multiprovider.config import Config, _discover_real_codex
from codex_multiprovider.paths import config_path
from codex_multiprovider.security import (
    SecurityError,
    atomic_json,
    ensure_private_directory,
    read_json,
    validate_private_file,
)


def test_atomic_state_is_owner_only(tmp_path: Path) -> None:
    root = ensure_private_directory(tmp_path / "state")
    target = root / "value.json"
    atomic_json(target, {"secret": "synthetic"})
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert read_json(validate_private_file(target)) == {"secret": "synthetic"}


def test_private_file_rejects_group_or_world_access(tmp_path: Path) -> None:
    path = tmp_path / "auth.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o640)
    with pytest.raises(SecurityError, match="another user"):
        validate_private_file(path)


def test_config_round_trip_hides_credential_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(tmp_path / "state"))
    executable = tmp_path / "codex"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o700)
    config = Config(real_codex=str(executable)).with_value(
        "openrouter-credential-command", "/bin/printf synthetic-secret"
    )
    config.save()
    loaded = Config.load()
    assert loaded == config
    assert loaded.public_view()["openrouter_credential_command_configured"] is True
    assert "synthetic-secret" not in str(loaded.public_view())
    assert stat.S_IMODE(config_path().stat().st_mode) == 0o600


def test_discovery_does_not_select_its_own_wrapper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(tmp_path))
    wrapper = tmp_path / "install" / "codex-multiprovider-codex"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text("#!/bin/sh\n", encoding="utf-8")
    wrapper.chmod(0o700)
    monkeypatch.setenv("CODEX_MULTIPROVIDER_REAL_CODEX", str(wrapper))
    monkeypatch.setenv("PATH", str(wrapper.parent))
    assert _discover_real_codex() != str(wrapper.resolve())


def test_state_root_rejects_foreign_owner_signal(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o755)
    ensure_private_directory(root)
    assert stat.S_IMODE(os.stat(root).st_mode) == 0o700
