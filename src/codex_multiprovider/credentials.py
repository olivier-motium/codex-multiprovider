from __future__ import annotations

import hmac
import shlex
from pathlib import Path
from typing import Any

from .config import Config
from .keychain import load_openrouter_credential, store_openrouter_credential
from .paths import install_root
from .providers.kimi import OpenRouterRuntime


def keychain_command() -> str:
    helper = install_root() / "openrouter-keychain"
    return f"{shlex.quote(str(helper))} get"


def migrate_openrouter_to_keychain(config: Config) -> dict[str, Any]:
    configured = config.openrouter_credential_command
    if not configured:
        raise ValueError("OpenRouter credential command is not configured")
    helper = Path(shlex.split(keychain_command())[0])
    if not helper.is_file():
        raise ValueError("Keychain helper is not installed; run install first")
    if shlex.split(configured) == shlex.split(keychain_command()):
        credential = load_openrouter_credential()
        return {
            "stored": True,
            "source": "macos-keychain",
            "credential_command_updated": False,
            "credential_available": bool(credential),
        }

    credential = OpenRouterRuntime(config.openrouter_base_url, configured).credential()
    store_openrouter_credential(credential)
    stored = load_openrouter_credential()
    if not hmac.compare_digest(stored, credential):
        raise ValueError("OpenRouter Keychain round trip did not preserve the credential")
    updated = config.with_value("openrouter_credential_command", keychain_command())
    updated.save()
    return {
        "stored": True,
        "source": "macos-keychain",
        "credential_command_updated": True,
        "credential_available": True,
    }
