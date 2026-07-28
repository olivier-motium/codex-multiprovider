from __future__ import annotations

import importlib.resources
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from ..capability import CapabilityError, probe, verified
from ..config import Config
from ..paths import install_root, runtime_root, state_root
from ..security import atomic_write, ensure_private_directory

CLAUDE_SDK_VERSION = "0.3.220"


class LifecycleError(RuntimeError):
    pass


def install(*, install_node: bool = True) -> dict[str, Any]:
    if platform.system() != "Darwin":
        raise LifecycleError("installation is supported only on macOS")
    config = Config.load()
    if not config.real_codex:
        raise LifecycleError("real Codex executable was not discovered; configure it first")
    root = ensure_private_directory(install_root())
    worker_root = ensure_private_directory(runtime_root() / "worker")
    package = importlib.resources.files("codex_multiprovider") / "worker"
    for name in ("package.json", "package-lock.json", "claude_worker.mjs"):
        data = (package / name).read_bytes()
        atomic_write(worker_root / name, data, mode=0o700 if name.endswith(".mjs") else 0o600)
    if install_node and config.claude_cli:
        npm = shutil.which("npm")
        if npm is None:
            raise LifecycleError("npm is required to install the pinned Claude worker")
        result = subprocess.run(
            [npm, "ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund"],
            cwd=worker_root,
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if result.returncode != 0:
            raise LifecycleError("pinned Claude worker dependency installation failed")
    wrapper = root / "codex-multiprovider-codex"
    script = (
        f'#!/bin/sh\nexec {json.dumps(sys.executable)} -m codex_multiprovider.mux "$@"\n'
    ).encode()
    atomic_write(wrapper, script, mode=0o700)
    auth_helper = root / "openrouter-auth"
    helper_script = (
        f'#!/bin/sh\nexec {json.dumps(sys.executable)} -m codex_multiprovider.credential "$@"\n'
    ).encode()
    atomic_write(auth_helper, helper_script, mode=0o700)
    receipt = probe(config.real_codex)
    return {
        "installed": True,
        "codex_cli_path": str(wrapper),
        "worker_ready": _claude_sdk_ready(worker_root) if config.claude_cli else True,
        "codex_user_agent": receipt["user_agent"],
    }


def doctor() -> dict[str, Any]:
    config = Config.load()
    checks: dict[str, dict[str, Any]] = {}

    def check(name: str, ok: bool, detail: str) -> None:
        checks[name] = {"ok": ok, "detail": detail}

    check("platform", platform.system() == "Darwin", platform.system())
    real = Path(config.real_codex) if config.real_codex else None
    check(
        "real_codex",
        bool(real and real.is_file() and os.access(real, os.X_OK)),
        str(real) if real else "not configured",
    )
    receipt_ok = bool(config.real_codex and verified(config.real_codex))
    if config.real_codex and not receipt_ok:
        try:
            probe(config.real_codex)
            receipt_ok = True
        except (CapabilityError, OSError) as error:
            receipt_detail = str(error)
        else:
            receipt_detail = "fresh exact-executable protocol receipt"
    else:
        receipt_detail = "exact-executable protocol receipt" if receipt_ok else "unavailable"
    check("codex_protocol", receipt_ok, receipt_detail)
    auth_helper = install_root() / "openrouter-auth"
    openrouter_ready = bool(
        config.openrouter_credential_command
        and auth_helper.is_file()
        and os.access(auth_helper, os.X_OK)
    )
    openrouter_detail = (
        "credential command and core auth helper configured"
        if openrouter_ready
        else "core auth helper unavailable"
        if config.openrouter_credential_command
        else "not configured"
    )
    check("openrouter", openrouter_ready, openrouter_detail)
    claude_paths = bool(
        config.claude_cli
        and Path(config.claude_cli).is_file()
        and config.claude_config_dir
        and Path(config.claude_config_dir).is_dir()
    )
    check("claude_paths", claude_paths, "configured" if claude_paths else "not configured")
    worker_root = runtime_root() / "worker"
    worker_ready = (worker_root / "claude_worker.mjs").is_file() and (
        _claude_sdk_ready(worker_root) if config.claude_cli else True
    )
    check("claude_worker", worker_ready, str(worker_root))
    wrapper = install_root() / "codex-multiprovider-codex"
    check("wrapper", wrapper.is_file() and os.access(wrapper, os.X_OK), str(wrapper))
    return {
        "ok": all(value["ok"] for value in checks.values()),
        "checks": checks,
        "config": config.public_view(),
    }


def _claude_sdk_ready(worker_root: Path) -> bool:
    package = worker_root / "node_modules" / "@anthropic-ai" / "claude-agent-sdk" / "package.json"
    try:
        value = json.loads(package.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return value.get("version") == CLAUDE_SDK_VERSION


def uninstall() -> dict[str, Any]:
    removed: list[str] = []
    for path in (install_root(), runtime_root()):
        if not path.exists():
            continue
        if state_root() not in path.parents:
            raise LifecycleError("refusing to remove a path outside the state root")
        shutil.rmtree(path)
        removed.append(path.name)
    return {"uninstalled": True, "removed": removed, "accounts_preserved": True}


def acceptance(provider: str) -> dict[str, Any]:
    report = doctor()
    if provider == "openai":
        required = {"real_codex", "codex_protocol", "wrapper"}
    elif provider == "kimi":
        required = {"real_codex", "codex_protocol", "wrapper", "openrouter"}
    elif provider == "claude":
        required = {"real_codex", "codex_protocol", "wrapper", "claude_paths", "claude_worker"}
    else:
        raise LifecycleError(f"unknown provider: {provider}")
    checks = report["checks"]
    if provider == "kimi":
        helper = install_root() / "openrouter-auth"
        credential_ok = False
        if all(checks[name]["ok"] for name in required):
            try:
                result = subprocess.run(
                    [str(helper), "get"],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=160,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            else:
                credential = result.stdout.strip()
                credential_ok = (
                    result.returncode == 0 and bool(credential) and "\n" not in credential
                )
        checks["openrouter_credential"] = {
            "ok": credential_ok,
            "detail": "credential command succeeded" if credential_ok else "credential unavailable",
        }
        required.add("openrouter_credential")
    passed = all(checks[name]["ok"] for name in required)
    return {
        "provider": provider,
        "passed": passed,
        "checks": {name: checks[name] for name in sorted(required)},
    }
