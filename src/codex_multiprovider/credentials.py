from __future__ import annotations

import dataclasses
from typing import Any

from .config import Config
from .providers.kimi import KimiConfigurationError, OpenRouterRuntime


def import_openrouter_credential(config: Config) -> dict[str, Any]:
    if config.openrouter_api_key:
        return {
            "stored": True,
            "source": "config",
            "credential_command_cleared": False,
        }
    configured = config.openrouter_credential_command
    if not configured:
        raise ValueError("OpenRouter credential command is not configured")
    try:
        credential = OpenRouterRuntime(config.openrouter_base_url, configured).credential()
    except KimiConfigurationError as error:
        raise ValueError(str(error)) from error
    updated = dataclasses.replace(
        config,
        openrouter_api_key=credential,
        openrouter_credential_command=None,
    )
    updated.save()
    return {
        "stored": True,
        "source": "credential-command",
        "credential_command_cleared": True,
    }
