from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass
from typing import Any

from ..catalog import KIMI_MODEL

PROVIDER = "openrouter"
CONTEXT_WINDOW = 1_048_576
EFFORTS = {"low", "high", "max"}


class KimiConfigurationError(RuntimeError):
    pass


@dataclass(frozen=True)
class OpenRouterRuntime:
    base_url: str
    credential_command: str

    def credential(self) -> str:
        command = shlex.split(self.credential_command)
        if not command:
            raise KimiConfigurationError("OpenRouter credential command is empty")
        environment = {
            name: value
            for name, value in os.environ.items()
            if name in {"HOME", "PATH", "USER", "LOGNAME", "SHELL", "TMPDIR"}
        }
        try:
            result = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
                env=environment,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise KimiConfigurationError("OpenRouter credential command failed") from error
        credential = result.stdout.strip()
        if not credential or "\n" in credential or len(credential) > 4096:
            raise KimiConfigurationError("OpenRouter credential command returned invalid data")
        return credential


def codex_overrides(base_url: str, auth_helper: str) -> list[str]:
    return [
        "-c",
        'model_providers.openrouter.name="OpenRouter"',
        "-c",
        f"model_providers.openrouter.base_url={json.dumps(base_url)}",
        "-c",
        'model_providers.openrouter.wire_api="responses"',
        "-c",
        "model_providers.openrouter.supports_websockets=false",
        "-c",
        "model_providers.openrouter.request_max_retries=1",
        "-c",
        "model_providers.openrouter.stream_max_retries=1",
        "-c",
        f"model_providers.openrouter.auth.command={json.dumps(auth_helper)}",
        "-c",
        'model_providers.openrouter.auth.args=["get"]',
        "-c",
        "model_providers.openrouter.auth.refresh_interval_ms=3600000",
        "-c",
        "model_providers.openrouter.auth.timeout_ms=150000",
        "-c",
        'model_providers.claude-code-local.name="Claude Code (local)"',
        "-c",
        'model_providers.claude-code-local.base_url="http://127.0.0.1:9/v1"',
        "-c",
        'model_providers.claude-code-local.wire_api="responses"',
        "-c",
        "model_providers.claude-code-local.supports_websockets=false",
        "-c",
        "model_providers.claude-code-local.request_max_retries=0",
        "-c",
        "model_providers.claude-code-local.stream_max_retries=0",
    ]


def selected_model(params: dict[str, Any]) -> str | None:
    model = params.get("model")
    if isinstance(model, str) and model:
        return model
    collaboration = params.get("collaborationMode")
    if isinstance(collaboration, dict):
        settings = collaboration.get("settings")
        if isinstance(settings, dict) and isinstance(settings.get("model"), str):
            return settings["model"]
    return None


def normalize_start(params: dict[str, Any]) -> None:
    params["modelProvider"] = PROVIDER
    config = params.setdefault("config", {})
    if not isinstance(config, dict):
        raise KimiConfigurationError("Kimi request config is not an object")
    config["model_context_window"] = CONTEXT_WINDOW
    effort = config.get("model_reasoning_effort")
    if effort not in EFFORTS:
        config["model_reasoning_effort"] = "max"


def normalize_bound_turn(params: dict[str, Any]) -> None:
    params["model"] = KIMI_MODEL
    collaboration = params.get("collaborationMode")
    if isinstance(collaboration, dict) and isinstance(collaboration.get("settings"), dict):
        collaboration["settings"]["model"] = KIMI_MODEL
    normalize_start(params)
