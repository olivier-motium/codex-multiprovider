from __future__ import annotations

import os
from pathlib import Path


def state_root() -> Path:
    override = os.environ.get("CODEX_MULTIPROVIDER_HOME")
    return Path(override).expanduser() if override else Path.home() / ".codex-multiprovider"


def config_path() -> Path:
    return state_root() / "config.json"


def accounts_root() -> Path:
    return state_root() / "accounts"


def runtime_root() -> Path:
    return state_root() / "runtime"


def install_root() -> Path:
    return state_root() / "install"
