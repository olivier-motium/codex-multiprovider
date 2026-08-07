from __future__ import annotations

import importlib.resources
import json
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from ..capability import CapabilityError, probe, verified
from ..catalog import CLAUDE_MODELS
from ..config import Config
from ..paths import install_root, runtime_root, state_root
from ..processes import parse_process_table, stale_desktop_processes
from ..providers.claude_route import AIAccountsClaudeRoute, ClaudeRouteError
from ..security import (
    atomic_json,
    atomic_write,
    canonical_json,
    ensure_private_directory,
    validate_private_file,
)

CLAUDE_SDK_VERSION = "0.3.220"
INSTALL_RECEIPT_SCHEMA = 4
ORCHESTRATOR_SKILL_NAMES = (
    "luna-orchestrator",
    "opus-orchestrator",
    "deepseek-orchestrator",
)
SCHEMA_THREE_SKILL_NAMES = ("luna-orchestrator", "opus-orchestrator")
ORCHESTRATOR_SKILL_NAME = ORCHESTRATOR_SKILL_NAMES[0]
LEGACY_LUNA_SKILL_NAME = "luna-worker"
ORCHESTRATOR_SKILL_FILES = ("SKILL.md", "agents/openai.yaml")
LEGACY_APP_SERVER_SUPERVISORS = (
    "com.olivier.codex-kimi-k3-adapter",
    "com.olivier.codex-kimi-k3-refresh",
)


class LifecycleError(RuntimeError):
    pass


def _atomic_write_if_changed(path: Path, data: bytes, *, mode: int) -> bool:
    """Atomically update an install artifact only when its bytes or mode differ."""
    try:
        info = path.lstat()
        unchanged = (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == mode
            and path.read_bytes() == data
        )
    except OSError:
        unchanged = False
    if unchanged:
        return False
    atomic_write(path, data, mode=mode)
    return True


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
    previous_receipt = _read_install_receipt_bytes()
    previous_skill_records = _receipt_skill_records()
    legacy_skill_paths = _legacy_receipt_skill_paths()
    codex_home = _ensure_owned_directory(_codex_home())
    skills_directory = _ensure_owned_directory(codex_home / "skills")
    skill_paths = {
        name: (
            skills_directory / name,
            _orchestrator_skill_target(name),
        )
        for name in ORCHESTRATOR_SKILL_NAMES
    }
    previous_by_name = {
        name: (link, target)
        for name, link, target in previous_skill_records or ()
    }
    for name, (skill_link, skill_target) in skill_paths.items():
        if skill_link.is_symlink():
            if (
                not _symlink_points_to(skill_link, skill_target)
                or previous_by_name.get(name) != (skill_link, skill_target)
            ):
                raise LifecycleError(
                    f"refusing to replace existing {name} skill link: {skill_link}"
                )
        elif skill_link.exists():
            raise LifecycleError(
                f"refusing to replace existing {name} skill path: {skill_link}"
            )

    claude_route_ready, _claude_route_detail = _claude_route_status()
    claude_worker_required = bool(config.claude_cli or claude_route_ready)
    root = ensure_private_directory(install_root())
    worker_root = ensure_private_directory(runtime_root() / "worker")
    package = importlib.resources.files("codex_multiprovider") / "worker"
    for name in ("package.json", "package-lock.json", "claude_worker.mjs"):
        data = (package / name).read_bytes()
        _atomic_write_if_changed(
            worker_root / name,
            data,
            mode=0o700 if name.endswith(".mjs") else 0o600,
        )
    if install_node and claude_worker_required:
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
    _atomic_write_if_changed(
        wrapper,
        _launcher_script("codex_multiprovider.mux"),
        mode=0o700,
    )
    auth_helper = root / "openrouter-auth"
    _atomic_write_if_changed(
        auth_helper,
        _launcher_script("codex_multiprovider.credential"),
        mode=0o700,
    )
    cli_path = root / "codex-multiprovider"
    _atomic_write_if_changed(
        cli_path,
        _launcher_script("codex_multiprovider.cli"),
        mode=0o700,
    )

    for name in ORCHESTRATOR_SKILL_NAMES:
        installed_skill = ensure_private_directory(root / "skills" / name)
        source = _orchestrator_skill_source(name)
        for relative in ORCHESTRATOR_SKILL_FILES:
            destination = installed_skill / relative
            ensure_private_directory(destination.parent)
            _atomic_write_if_changed(
                destination,
                (source / relative).read_bytes(),
                mode=0o600,
            )

    new_skill_records = tuple(
        (name, skill_link, skill_target)
        for name, (skill_link, skill_target) in skill_paths.items()
    )
    _write_install_receipt(new_skill_records)
    created_skill_links: list[tuple[Path, Path]] = []
    try:
        for _name, (skill_link, skill_target) in skill_paths.items():
            if not skill_link.is_symlink():
                skill_link.symlink_to(skill_target, target_is_directory=True)
                created_skill_links.append((skill_link, skill_target))
    except OSError:
        for created_link, created_target in reversed(created_skill_links):
            if _symlink_points_to(created_link, created_target):
                created_link.unlink()
        _restore_install_receipt(previous_receipt)
        raise

    for name, previous_link, previous_target in previous_skill_records or ():
        current_link, current_target = skill_paths.get(name, (None, None))
        if (
            (previous_link, previous_target) != (current_link, current_target)
            and _symlink_points_to(previous_link, previous_target)
        ):
            previous_link.unlink()
    if legacy_skill_paths is not None:
        legacy_link, legacy_target = legacy_skill_paths
        if _symlink_points_to(legacy_link, legacy_target):
            legacy_link.unlink()
        if legacy_target == (install_root() / "skills" / LEGACY_LUNA_SKILL_NAME).resolve(
            strict=False
        ):
            shutil.rmtree(legacy_target, ignore_errors=True)

    return {
        "installed": True,
        "codex_cli_path": str(wrapper),
        "cli_path": str(cli_path),
        "orchestrator_skill_path": str(skill_paths[ORCHESTRATOR_SKILL_NAME][0]),
        "orchestrator_skill_paths": {
            name: str(link_target[0]) for name, link_target in skill_paths.items()
        },
        "worker_ready": (
            _claude_sdk_ready(worker_root) if claude_worker_required else True
        ),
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
        config.openrouter_api_key
        and _launcher_ready(auth_helper, "codex_multiprovider.credential")
    )
    openrouter_detail = (
        "OpenRouter API key and auth helper configured"
        if openrouter_ready
        else "core auth helper unavailable"
        if config.openrouter_api_key
        else "credential command is ready for one-time import"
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
    claude_route_ready, claude_route_detail = _claude_route_status()
    check("claude_route", claude_route_ready, claude_route_detail)
    worker_root = runtime_root() / "worker"
    worker_ready = (worker_root / "claude_worker.mjs").is_file() and (
        _claude_sdk_ready(worker_root) if (claude_paths or claude_route_ready) else True
    )
    check("claude_worker", worker_ready, str(worker_root))
    wrapper = install_root() / "codex-multiprovider-codex"
    check("wrapper", _launcher_ready(wrapper, "codex_multiprovider.mux"), str(wrapper))
    if real and _is_desktop_codex(real):
        legacy_ok, legacy_detail = _legacy_app_server_supervisors_ready()
        check("legacy_app_server_supervisors", legacy_ok, legacy_detail)
        environment_ok, environment_detail = _desktop_environment_ready(wrapper)
        check("desktop_environment", environment_ok, environment_detail)
        coherence_ok, coherence_detail = _desktop_version_coherence(real)
        check("desktop_version_coherence", coherence_ok, coherence_detail)
        runtime_ok, runtime_detail = _desktop_runtime_ready(real)
        check("desktop_runtime", runtime_ok, runtime_detail)
    cli_path = install_root() / "codex-multiprovider"
    check(
        "cli",
        _launcher_ready(cli_path, "codex_multiprovider.cli"),
        str(cli_path),
    )
    skill_ok, skill_detail = _installed_orchestrator_skills_ready()
    check("orchestrator_skill", skill_ok, skill_detail)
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


def _claude_route_status() -> tuple[bool, str]:
    try:
        route = AIAccountsClaudeRoute.discover()
    except (ClaudeRouteError, OSError):
        return False, "AI Accounts exact-model launcher unavailable"
    if not all(route.supports(model) for model in CLAUDE_MODELS):
        return False, "AI Accounts does not advertise every projected Claude model"
    return True, "AI Accounts exact-model launcher ready"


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


def _is_desktop_codex(real_codex: Path) -> bool:
    return real_codex.parts[-3:] == ("Contents", "Resources", "codex") and any(
        part in {"ChatGPT.app", "Codex.app"} for part in real_codex.parts
    )


def _desktop_environment_ready(wrapper: Path) -> tuple[bool, str]:
    try:
        result = subprocess.run(
            ["/bin/launchctl", "getenv", "CODEX_CLI_PATH"],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False, "could not read the desktop launch environment"
    configured = result.stdout.strip()
    if result.returncode == 0 and configured == str(wrapper):
        return True, "CODEX_CLI_PATH points to the installed wrapper"
    return False, "CODEX_CLI_PATH is not the installed wrapper"


def _legacy_app_server_supervisors_ready(
    launch_agents: Path | None = None,
) -> tuple[bool, str]:
    directory = launch_agents or Path.home() / "Library" / "LaunchAgents"
    try:
        disabled_result = subprocess.run(
            ["/bin/launchctl", "print-disabled", f"gui/{os.getuid()}"],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        disabled_text = ""
    else:
        disabled_text = disabled_result.stdout if disabled_result.returncode == 0 else ""
    conflicts: list[str] = []
    for label in LEGACY_APP_SERVER_SUPERVISORS:
        configured = (directory / f"{label}.plist").exists()
        disabled = f'"{label}" => disabled' in disabled_text
        try:
            loaded = subprocess.run(
                ["/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            ).returncode == 0
        except (OSError, subprocess.SubprocessError):
            loaded = configured
        if loaded or (configured and not disabled):
            conflicts.append(label)
    if conflicts:
        return False, "superseded app-server supervisors remain enabled: " + ", ".join(conflicts)
    return True, "superseded app-server supervisors are retired"


def _desktop_runtime_ready(real_codex: Path) -> tuple[bool, str]:
    app_name = next(
        (part for part in real_codex.parts if part in {"ChatGPT.app", "Codex.app"}),
        None,
    )
    if app_name is None:
        return False, "desktop application bundle was not identified"
    app_executable = str(
        Path("/Applications")
        / app_name
        / "Contents"
        / "MacOS"
        / app_name.removesuffix(".app")
    )
    try:
        result = subprocess.run(
            ["/bin/ps", "-axo", "pid=,ppid=,pgid=,command="],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False, "could not inspect the desktop process tree"
    state = _desktop_process_state(result.stdout, app_executable)
    if state == "stopped":
        return True, "desktop is not running; its next launch will load the wrapper"
    if state == "integrated":
        return True, "running desktop app-server is routed through the wrapper"
    if state == "conflicted":
        return False, "orphaned multiprovider processes conflict with the active wrapper"
    return False, "running desktop app-server is stale; fully quit and reopen Codex"


_PS_ROW = re.compile(
    r"^\s*(?P<pid>\d+)\s+\d+\s+\d+\s+"
    r"(?P<started>[A-Z][a-z]{2}\s+[A-Z][a-z]{2}\s+\d{1,2}\s+"
    r"\d{2}:\d{2}:\d{2}\s+\d{4})\s+(?P<command>.+)$"
)


def _desktop_version_coherence(
    real_codex: Path,
    *,
    processes: str | None = None,
) -> tuple[bool, str]:
    """Reject acceptance evidence from an app updated beneath a live process."""
    app_bundle = next(
        (
            Path(*real_codex.parts[: index + 1])
            for index, part in enumerate(real_codex.parts)
            if part in {"ChatGPT.app", "Codex.app"}
        ),
        None,
    )
    if app_bundle is None:
        return False, "desktop application bundle was not identified"
    versions = (
        app_bundle
        / "Contents"
        / "Frameworks"
        / "Codex Framework.framework"
        / "Versions"
    )
    try:
        disk_versions = sorted(
            path.name
            for path in versions.iterdir()
            if path.name != "Current" and path.is_dir()
        )
    except OSError:
        return False, "desktop framework version on disk could not be read"
    if len(disk_versions) != 1:
        return False, "desktop framework update is incomplete or ambiguous"
    disk_version = disk_versions[0]
    if processes is None:
        try:
            result = subprocess.run(
                ["/bin/ps", "-axo", "pid=,ppid=,pgid=,lstart=,command="],
                check=True,
                capture_output=True,
                text=True,
                timeout=2,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.SubprocessError):
            return False, "could not inspect running desktop framework versions"
        processes = result.stdout
    app_executable = str(
        app_bundle / "Contents" / "MacOS" / app_bundle.stem
    )
    roots: list[tuple[int, float]] = []
    for line in processes.splitlines():
        match = _PS_ROW.match(line)
        if match is None or match.group("command") != app_executable:
            continue
        try:
            started = time.mktime(
                time.strptime(match.group("started"), "%a %b %d %H:%M:%S %Y")
            )
        except ValueError:
            return False, "running desktop start time could not be read"
        roots.append((int(match.group("pid")), started))
    if not roots:
        return True, f"desktop is stopped; disk framework is {disk_version}"
    if len(roots) != 1:
        return False, "multiple desktop application processes are running"
    try:
        bundle_mtime = app_bundle.stat().st_mtime
    except OSError:
        return False, "desktop bundle timestamp could not be read"
    if bundle_mtime > roots[0][1] + 1:
        return False, "desktop bundle changed after the running application started"
    pattern = re.compile(
        re.escape(str(versions)) + r"/(?P<version>[^/\s]+)/"
    )
    running_versions = {match.group("version") for match in pattern.finditer(processes)}
    if not running_versions:
        return False, "running desktop framework version could not be observed"
    if running_versions != {disk_version}:
        return False, (
            "running and on-disk desktop framework versions differ: "
            + ", ".join(sorted(running_versions))
            + f" vs {disk_version}"
        )
    return True, f"running and on-disk desktop framework are {disk_version}"


def _desktop_process_state(processes: str, app_executable: str) -> str:
    parsed = parse_process_table(processes)
    rows = {row.pid: (row.ppid, row.command) for row in parsed}
    roots = {pid for pid, (_, command) in rows.items() if command == app_executable}
    descendants = set(roots)
    changed = True
    while changed:
        changed = False
        for pid, (parent, _) in rows.items():
            if parent in descendants and pid not in descendants:
                descendants.add(pid)
                changed = True
    app_name = Path(app_executable).name
    real_codex = f"/Applications/{app_name}.app/Contents/Resources/codex"
    if stale_desktop_processes(
        processes,
        real_codex=real_codex,
        current_pid=-1,
    ):
        return "conflicted"
    if any(
        row.ppid == 1
        and ".codex-multiprovider/runtime/worker/claude_worker.mjs" in row.command
        for row in parsed
    ):
        return "conflicted"
    if not roots:
        return "stopped"
    if any(
        "-m codex_multiprovider.mux" in rows[pid][1]
        for pid in descendants
        if pid not in roots
    ):
        return "integrated"
    return "stale"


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


def _orchestrator_skill_source(skill_name: str) -> Path:
    if skill_name not in ORCHESTRATOR_SKILL_NAMES:
        raise LifecycleError(f"unknown orchestrator skill: {skill_name}")
    candidates = (
        Path(sys.prefix)
        / "share"
        / "codex-multiprovider"
        / "skills"
        / skill_name,
        Path(__file__).resolve().parents[3] / "skills" / skill_name,
    )
    for candidate in candidates:
        if all((candidate / relative).is_file() for relative in ORCHESTRATOR_SKILL_FILES):
            return candidate
    raise LifecycleError(f"bundled {skill_name} skill files are unavailable")


def _orchestrator_skill_target(skill_name: str) -> Path:
    if skill_name not in ORCHESTRATOR_SKILL_NAMES:
        raise LifecycleError(f"unknown orchestrator skill: {skill_name}")
    return (install_root() / "skills" / skill_name).expanduser().resolve(strict=False)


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


def _write_install_receipt(
    skill_records: tuple[tuple[str, Path, Path], ...],
) -> None:
    payload = {
        "schema": INSTALL_RECEIPT_SCHEMA,
        "skills": [
            {
                "name": name,
                "link": str(link.absolute()),
                "target": str(target.resolve(strict=False)),
            }
            for name, link, target in skill_records
        ],
    }
    _atomic_write_if_changed(
        _install_receipt_path(),
        canonical_json(payload) + b"\n",
        mode=0o600,
    )


def _write_legacy_install_receipt(skill_link: Path, skill_target: Path) -> None:
    atomic_json(
        _install_receipt_path(),
        {
            "schema": 1,
            "luna_skill_link": str(skill_link.absolute()),
            "luna_skill_target": str(skill_target.resolve(strict=False)),
        },
    )


def _read_install_receipt_payload() -> dict[str, Any] | None:
    try:
        payload = json.loads(
            validate_private_file(_install_receipt_path()).read_text(encoding="utf-8")
        )
    except (OSError, RuntimeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _read_install_receipt_bytes() -> bytes | None:
    try:
        return validate_private_file(_install_receipt_path()).read_bytes()
    except (OSError, RuntimeError, ValueError):
        return None


def _restore_install_receipt(previous_receipt: bytes | None) -> None:
    if previous_receipt is None:
        _install_receipt_path().unlink(missing_ok=True)
        return
    atomic_write(_install_receipt_path(), previous_receipt)


def _receipt_record_is_valid(name: str, link: Path, target: Path) -> bool:
    return (
        name in ORCHESTRATOR_SKILL_NAMES
        and link.is_absolute()
        and target.is_absolute()
        and target.resolve(strict=False) == _orchestrator_skill_target(name)
        and link.name == name
        and link.parent.name == "skills"
    )


def _receipt_skill_records() -> tuple[tuple[str, Path, Path], ...] | None:
    payload = _read_install_receipt_payload()
    if payload is None:
        return None
    schema = payload.get("schema")
    if schema in {3, INSTALL_RECEIPT_SCHEMA}:
        expected_names = (
            ORCHESTRATOR_SKILL_NAMES
            if schema == INSTALL_RECEIPT_SCHEMA
            else SCHEMA_THREE_SKILL_NAMES
        )
        raw_skills = payload.get("skills")
        if (
            not isinstance(raw_skills, list)
            or len(raw_skills) != len(expected_names)
        ):
            return None
        parsed: dict[str, tuple[Path, Path]] = {}
        for raw_skill in raw_skills:
            if not isinstance(raw_skill, dict):
                return None
            name = raw_skill.get("name")
            link = raw_skill.get("link")
            target = raw_skill.get("target")
            if (
                not isinstance(name, str)
                or not isinstance(link, str)
                or not isinstance(target, str)
                or name in parsed
            ):
                return None
            link_path = Path(link)
            target_path = Path(target)
            if not _receipt_record_is_valid(name, link_path, target_path):
                return None
            parsed[name] = (link_path, target_path)
        if set(parsed) != set(expected_names):
            return None
        return tuple((name, *parsed[name]) for name in expected_names)
    if schema == 2:
        name = payload.get("skill_name")
        link = payload.get("skill_link")
        target = payload.get("skill_target")
        if (
            not isinstance(name, str)
            or not isinstance(link, str)
            or not isinstance(target, str)
        ):
            return None
        link_path = Path(link)
        target_path = Path(target)
        if not _receipt_record_is_valid(name, link_path, target_path):
            return None
        return ((name, link_path, target_path),)
    return None


def _receipt_skill_paths() -> tuple[Path, Path] | None:
    for name, link, target in _receipt_skill_records() or ():
        if name == ORCHESTRATOR_SKILL_NAME:
            return link, target
    return None


def _legacy_receipt_skill_paths() -> tuple[Path, Path] | None:
    payload = _read_install_receipt_payload()
    if not isinstance(payload, dict) or payload.get("schema") != 1:
        return None
    link = payload.get("luna_skill_link")
    target = payload.get("luna_skill_target")
    if not isinstance(link, str) or not isinstance(target, str):
        return None
    link_path = Path(link)
    target_path = Path(target)
    expected_target = (install_root() / "skills" / LEGACY_LUNA_SKILL_NAME).resolve(
        strict=False
    )
    if (
        not link_path.is_absolute()
        or not target_path.is_absolute()
        or target_path.resolve(strict=False) != expected_target
        or link_path.name != LEGACY_LUNA_SKILL_NAME
        or link_path.parent.name != "skills"
    ):
        return None
    return link_path, target_path


def _installed_orchestrator_skills_ready() -> tuple[bool, str]:
    skills_directory = _codex_home() / "skills"
    expected = tuple(
        (
            name,
            skills_directory / name,
            _orchestrator_skill_target(name),
        )
        for name in ORCHESTRATOR_SKILL_NAMES
    )
    try:
        if _receipt_skill_records() != expected:
            return False, str(skills_directory)
        for directory in (skills_directory.parent, skills_directory):
            info = directory.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o022
            ):
                return False, str(skills_directory)
        for name, link, target in expected:
            if not _symlink_points_to(link, target):
                return False, str(link)
            source = _orchestrator_skill_source(name)
            for relative in ORCHESTRATOR_SKILL_FILES:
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
        return False, str(skills_directory)
    return True, str(skills_directory)


def uninstall() -> dict[str, Any]:
    skill_links_removed: list[str] = []
    for name, skill_link, skill_target in _receipt_skill_records() or ():
        if _symlink_points_to(skill_link, skill_target):
            skill_link.unlink()
            skill_links_removed.append(name)
    legacy = _legacy_receipt_skill_paths()
    if legacy is not None:
        skill_link, skill_target = legacy
        if _symlink_points_to(skill_link, skill_target):
            skill_link.unlink()
            skill_links_removed.append(LEGACY_LUNA_SKILL_NAME)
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
        "skill_link_removed": bool(skill_links_removed),
        "skill_links_removed": skill_links_removed,
        "accounts_preserved": True,
    }


def acceptance(provider: str) -> dict[str, Any]:
    report = doctor()
    if provider == "openai":
        required = {
            "real_codex",
            "codex_protocol",
            "wrapper",
            "cli",
            "orchestrator_skill",
        }
    elif provider == "kimi":
        required = {"real_codex", "codex_protocol", "wrapper", "openrouter"}
    elif provider == "claude":
        required = {"real_codex", "codex_protocol", "wrapper", "claude_route", "claude_worker"}
    else:
        raise LifecycleError(f"unknown provider: {provider}")
    checks = report["checks"]
    required.update(
        name
        for name in (
            "desktop_environment",
            "desktop_version_coherence",
            "desktop_runtime",
        )
        if name in checks
    )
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
            "detail": "auth helper succeeded" if credential_ok else "credential unavailable",
        }
        required.add("openrouter_credential")
    passed = all(checks[name]["ok"] for name in required)
    return {
        "provider": provider,
        "passed": passed,
        "checks": {name: checks[name] for name in sorted(required)},
    }
