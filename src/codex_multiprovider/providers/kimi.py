from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass
from typing import Any

from ..catalog import DEEPSEEK_MODEL, KIMI_MODEL, OPENROUTER_MODELS

PROVIDER = "openrouter"
CONTEXT_WINDOW = 1_048_576
EFFORTS = {"low", "high", "max"}
MODEL_EFFORTS = {
    KIMI_MODEL: EFFORTS,
    # OpenRouter's xhigh is represented by the existing max effort value.
    DEEPSEEK_MODEL: {"high", "max"},
}
MODEL_DEFAULT_EFFORT = {
    KIMI_MODEL: "max",
    DEEPSEEK_MODEL: "max",
}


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


def normalized_effort(model: str, effort: object) -> str:
    if model not in OPENROUTER_MODELS:
        raise KimiConfigurationError("unsupported OpenRouter model")
    # DeepSeek's official xhigh level maps to Codex's existing max value.
    if model == DEEPSEEK_MODEL and effort == "xhigh":
        return "max"
    if isinstance(effort, str) and effort in MODEL_EFFORTS[model]:
        return effort
    return MODEL_DEFAULT_EFFORT[model]


def normalize_start(params: dict[str, Any], model: str | None = None) -> None:
    model = model or selected_model(params)
    if model not in OPENROUTER_MODELS:
        raise KimiConfigurationError("unsupported OpenRouter model")
    params["modelProvider"] = PROVIDER
    config = params.setdefault("config", {})
    if not isinstance(config, dict):
        raise KimiConfigurationError("OpenRouter request config is not an object")
    config["model_context_window"] = CONTEXT_WINDOW
    config["model_reasoning_effort"] = normalized_effort(
        model, config.get("model_reasoning_effort")
    )


def normalize_bound_turn(params: dict[str, Any], model: str = KIMI_MODEL) -> None:
    if model not in OPENROUTER_MODELS:
        raise KimiConfigurationError("unsupported OpenRouter model")
    params["model"] = model
    collaboration = params.get("collaborationMode")
    if isinstance(collaboration, dict) and isinstance(collaboration.get("settings"), dict):
        collaboration["settings"]["model"] = model
    normalize_start(params, model)
