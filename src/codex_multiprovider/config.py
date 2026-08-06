from __future__ import annotations

import dataclasses
import os
import shlex
import shutil
from pathlib import Path
from typing import Any

from .paths import config_path, install_root
from .security import SecurityError, atomic_json, read_json, validate_private_file

SCHEMA = 1


@dataclasses.dataclass(frozen=True)
class Config:
    real_codex: str | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_api_key: str | None = None
    openrouter_credential_command: str | None = None
    claude_cli: str | None = None
    claude_config_dir: str | None = None

    @classmethod
    def load(cls) -> Config:
        path = config_path()
        if not path.exists():
            return cls.discover()
        payload = read_json(validate_private_file(path))
        if payload.get("schema") != SCHEMA:
            raise SecurityError("unsupported configuration schema")
        values = payload.get("values")
        if not isinstance(values, dict):
            raise SecurityError("configuration values are missing")
        allowed = {field.name for field in dataclasses.fields(cls)}
        if set(values) - allowed:
            raise SecurityError("configuration has unknown keys")
        api_key = values.get("openrouter_api_key")
        if api_key is not None and not valid_openrouter_api_key(api_key):
            raise SecurityError("OpenRouter API key has an invalid shape")
        return cls(**values)

    @classmethod
    def discover(cls) -> Config:
        return cls(
            real_codex=_discover_real_codex(),
            claude_cli=shutil.which("claude"),
            claude_config_dir=os.environ.get("CLAUDE_CONFIG_DIR"),
        )

    def save(self) -> None:
        atomic_json(config_path(), {"schema": SCHEMA, "values": dataclasses.asdict(self)})

    def with_value(self, key: str, value: str) -> Config:
        normalized = key.replace("-", "_")
        allowed = {field.name for field in dataclasses.fields(self)}
        if normalized not in allowed:
            raise ValueError(f"unknown configuration key: {key}")
        if normalized in {"real_codex", "claude_cli"}:
            value = str(Path(value).expanduser().resolve(strict=True))
        elif normalized == "claude_config_dir":
            directory = Path(value).expanduser().resolve(strict=True)
            if not directory.is_dir():
                raise ValueError("Claude config path is not a directory")
            value = str(directory)
        elif normalized == "openrouter_api_key":
            if not valid_openrouter_api_key(value):
                raise ValueError("OpenRouter API key has an invalid shape")
        elif normalized == "openrouter_credential_command":
            if not shlex.split(value):
                raise ValueError("credential command is empty")
        elif normalized == "openrouter_base_url":
            if not value.startswith("https://"):
                raise ValueError("OpenRouter base URL must use HTTPS")
            value = value.rstrip("/")
        return dataclasses.replace(self, **{normalized: value})

    def public_view(self) -> dict[str, Any]:
        return {
            "real_codex": self.real_codex,
            "openrouter_base_url": self.openrouter_base_url,
            "openrouter_api_key_configured": bool(self.openrouter_api_key),
            "openrouter_credential_command_configured": bool(self.openrouter_credential_command),
            "claude_cli": self.claude_cli,
            "claude_config_dir": self.claude_config_dir,
        }


def valid_openrouter_api_key(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and "\n" not in value
        and "\r" not in value
        and len(value) <= 4096
    )


def _discover_real_codex() -> str | None:
    override = os.environ.get("CODEX_MULTIPROVIDER_REAL_CODEX")
    candidates = [
        override,
        "/Applications/ChatGPT.app/Contents/Resources/codex",
        "/Applications/Codex.app/Contents/Resources/codex",
        shutil.which("codex"),
    ]
    own_wrapper = (install_root() / "codex-multiprovider-codex").resolve()
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            continue
        if resolved.is_file() and os.access(resolved, os.X_OK) and resolved != own_wrapper:
            return str(resolved)
    return None
