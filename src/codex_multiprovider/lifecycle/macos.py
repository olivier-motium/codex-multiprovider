from __future__ import annotations

import importlib.resources
import json
import os
import platform
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from ..capability import CapabilityError, probe, verified
from ..config import Config
from ..paths import install_root, runtime_root, state_root
from ..security import atomic_json, atomic_write, ensure_private_directory, validate_private_file

CLAUDE_SDK_VERSION = "0.3.220"
INSTALL_RECEIPT_SCHEMA = 1
LUNA_SKILL_FILES = ("SKILL.md", "agents/openai.yaml")


class LifecycleError(RuntimeError):
    pass


def install(*, install_node: bool = True) -> dict[str, Any]:
    if platform.system() != "Darwin":
        raise LifecycleError("installation is supported only on macOS")
    config = Config.load()
    if not config.real_codex:
        raise LifecycleError("real Codex executable was not discovered; configure it first")
    with tempfile.TemporaryDirectory(
        prefix="codex-multiprovider-probe-", ignore_cleanup_errors=True
    ) as temporary_home:
        probe_home = Path(temporary_home)
        probe_home.chmod(0o700)
        receipt = probe(config.real_codex, codex_home=probe_home)
    skill_source = _luna_skill_source()
    skill_target = _luna_skill_target()
    previous_skill_paths = _receipt_skill_paths()
    codex_home = _ensure_owned_directory(_codex_home())
    skill_link = _ensure_owned_directory(codex_home / "skills") / "luna-worker"
    if skill_link.is_symlink():
        if (
            not _symlink_points_to(skill_link, skill_target)
            or previous_skill_paths != (skill_link, skill_target)
        ):
            raise LifecycleError(f"refusing to replace existing Luna skill link: {skill_link}")
    elif skill_link.exists():
        raise LifecycleError(f"refusing to replace existing Luna skill path: {skill_link}")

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
    atomic_write(wrapper, _launcher_script("codex_multiprovider.mux"), mode=0o700)
    auth_helper = root / "openrouter-auth"
    atomic_write(
        auth_helper,
        _launcher_script("codex_multiprovider.credential"),
        mode=0o700,
    )
    worker_cli = root / "codex-multiprovider"
    atomic_write(worker_cli, _launcher_script("codex_multiprovider.cli"), mode=0o700)

    installed_skill = ensure_private_directory(root / "skills" / "luna-worker")
    for relative in LUNA_SKILL_FILES:
        destination = installed_skill / relative
        ensure_private_directory(destination.parent)
        atomic_write(destination, (skill_source / relative).read_bytes(), mode=0o600)
    if not skill_link.is_symlink():
        _write_install_receipt(skill_link, skill_target)
        try:
            skill_link.symlink_to(skill_target, target_is_directory=True)
        except OSError:
            if previous_skill_paths is None:
                _install_receipt_path().unlink(missing_ok=True)
            else:
                _write_install_receipt(*previous_skill_paths)
            raise
    else:
        _write_install_receipt(skill_link, skill_target)
    if previous_skill_paths is not None:
        previous_link, previous_target = previous_skill_paths
        if previous_link != skill_link and _symlink_points_to(previous_link, previous_target):
            previous_link.unlink()

    return {
        "installed": True,
        "codex_cli_path": str(wrapper),
        "worker_cli_path": str(worker_cli),
        "luna_skill_path": str(skill_link),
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
        and _launcher_ready(auth_helper, "codex_multiprovider.credential")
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
    check("wrapper", _launcher_ready(wrapper, "codex_multiprovider.mux"), str(wrapper))
    worker_cli = install_root() / "codex-multiprovider"
    check(
        "luna_worker_cli",
        _launcher_ready(worker_cli, "codex_multiprovider.cli"),
        str(worker_cli),
    )
    luna_skill_ok, luna_skill_detail = _luna_skill_ready()
    check("luna_skill", luna_skill_ok, luna_skill_detail)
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


def _launcher_script(module: str) -> bytes:
    return f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -m {module} "$@"\n'.encode()


def _launcher_ready(path: Path, module: str) -> bool:
    try:
        return (
            path.is_file()
            and os.access(path, os.X_OK)
            and path.read_bytes() == _launcher_script(module)
        )
    except OSError:
        return False


def _codex_home() -> Path:
    configured = os.environ.get("CODEX_HOME")
    path = Path(configured).expanduser() if configured else Path.home() / ".codex"
    return path.resolve(strict=False)


def _ensure_owned_directory(path: Path) -> Path:
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = path.lstat()
    except OSError as error:
        raise LifecycleError(f"unable to create or inspect directory: {path}") from error
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise LifecycleError(f"directory is not owned by the current user: {path}")
    if stat.S_IMODE(info.st_mode) & 0o022:
        raise LifecycleError(f"directory is group- or other-writable: {path}")
    return path


def _luna_skill_source() -> Path:
    candidates = (
        Path(sys.prefix) / "share" / "codex-multiprovider" / "skills" / "luna-worker",
        Path(__file__).resolve().parents[3] / "skills" / "luna-worker",
    )
    for candidate in candidates:
        if all((candidate / relative).is_file() for relative in LUNA_SKILL_FILES):
            return candidate
    raise LifecycleError("bundled Luna skill files are unavailable")


def _luna_skill_target() -> Path:
    return (install_root() / "skills" / "luna-worker").expanduser().resolve(strict=False)


def _symlink_points_to(link: Path, target: Path) -> bool:
    if not link.is_symlink():
        return False
    try:
        linked = Path(os.readlink(link))
    except OSError:
        return False
    if not linked.is_absolute():
        linked = link.parent / linked
    return linked.resolve(strict=False) == target.resolve(strict=False)


def _install_receipt_path() -> Path:
    return install_root() / "install-receipt.json"


def _write_install_receipt(skill_link: Path, skill_target: Path) -> None:
    payload = {
        "schema": INSTALL_RECEIPT_SCHEMA,
        "luna_skill_link": str(skill_link.absolute()),
        "luna_skill_target": str(skill_target.resolve(strict=False)),
    }
    atomic_json(_install_receipt_path(), payload)


def _read_install_receipt() -> dict[str, str] | None:
    try:
        payload = json.loads(
            validate_private_file(_install_receipt_path()).read_text(encoding="utf-8")
        )
    except (OSError, RuntimeError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("schema") != INSTALL_RECEIPT_SCHEMA:
        return None
    link = payload.get("luna_skill_link")
    target = payload.get("luna_skill_target")
    if not isinstance(link, str) or not isinstance(target, str):
        return None
    return {"luna_skill_link": link, "luna_skill_target": target}


def _receipt_skill_paths() -> tuple[Path, Path] | None:
    receipt = _read_install_receipt()
    if receipt is None:
        return None
    link = Path(receipt["luna_skill_link"])
    target = Path(receipt["luna_skill_target"])
    expected_target = _luna_skill_target()
    if (
        not link.is_absolute()
        or not target.is_absolute()
        or target.resolve(strict=False) != expected_target
        or link.name != "luna-worker"
        or link.parent.name != "skills"
    ):
        return None
    return link, target


def _luna_skill_ready() -> tuple[bool, str]:
    link = _codex_home() / "skills" / "luna-worker"
    target = _luna_skill_target()
    try:
        if _receipt_skill_paths() != (link, target):
            return False, str(link)
        for directory in (link.parent.parent, link.parent):
            info = directory.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o022
            ):
                return False, str(link)
        if not _symlink_points_to(link, target):
            return False, str(link)
        source = _luna_skill_source()
        for relative in LUNA_SKILL_FILES:
            installed = target / relative
            info = installed.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077
                or installed.read_bytes() != (source / relative).read_bytes()
            ):
                return False, str(link)
    except (LifecycleError, OSError, RuntimeError, ValueError):
        return False, str(link)
    return True, str(link)


def uninstall() -> dict[str, Any]:
    skill_link_removed = False
    paths = _receipt_skill_paths()
    if paths is not None:
        skill_link, skill_target = paths
        if _symlink_points_to(skill_link, skill_target):
            skill_link.unlink()
            skill_link_removed = True
    removed: list[str] = []
    for path in (install_root(), runtime_root()):
        if not path.exists():
            continue
        if state_root() not in path.parents:
            raise LifecycleError("refusing to remove a path outside the state root")
        shutil.rmtree(path)
        removed.append(path.name)
    return {
        "uninstalled": True,
        "removed": removed,
        "luna_skill_link_removed": skill_link_removed,
        "accounts_preserved": True,
    }


def acceptance(provider: str) -> dict[str, Any]:
    report = doctor()
    if provider == "openai":
        required = {
            "real_codex",
            "codex_protocol",
            "wrapper",
            "luna_worker_cli",
            "luna_skill",
        }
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
