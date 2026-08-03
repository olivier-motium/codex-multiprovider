from __future__ import annotations

from pathlib import Path

from codex_multiprovider import credentials
from codex_multiprovider.config import Config


def test_migration_stores_verifies_and_rebinds_command(
    tmp_path: Path, monkeypatch
) -> None:
    helper = tmp_path / "openrouter-keychain"
    helper.write_text("launcher")
    saved: list[Config] = []
    stored: list[str] = []
    config = Config(
        real_codex="/bin/true",
        openrouter_credential_command="/synthetic/broker get",
    )

    monkeypatch.setattr(credentials, "keychain_command", lambda: f"{helper} get")
    monkeypatch.setattr(
        credentials.OpenRouterRuntime,
        "credential",
        lambda _runtime: "synthetic-secret",
    )
    monkeypatch.setattr(credentials, "store_openrouter_credential", stored.append)
    monkeypatch.setattr(
        credentials, "load_openrouter_credential", lambda: "synthetic-secret"
    )
    monkeypatch.setattr(Config, "save", lambda self: saved.append(self))

    result = credentials.migrate_openrouter_to_keychain(config)

    assert stored == ["synthetic-secret"]
    assert saved[0].openrouter_credential_command == f"{helper} get"
    assert result == {
        "stored": True,
        "source": "macos-keychain",
        "credential_command_updated": True,
        "credential_available": True,
    }


def test_migration_is_idempotent_when_keychain_is_already_configured(
    tmp_path: Path, monkeypatch
) -> None:
    helper = tmp_path / "openrouter-keychain"
    helper.write_text("launcher")
    config = Config(openrouter_credential_command=f"{helper} get")
    monkeypatch.setattr(credentials, "keychain_command", lambda: f"{helper} get")
    monkeypatch.setattr(
        credentials, "load_openrouter_credential", lambda: "synthetic-secret"
    )

    result = credentials.migrate_openrouter_to_keychain(config)

    assert result["credential_command_updated"] is False
    assert result["credential_available"] is True
