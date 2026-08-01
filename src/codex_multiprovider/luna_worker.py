from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .config import Config
from .security import SecurityError, validate_private_file

LUNA_DEVELOPER_INSTRUCTIONS = (
    'developer_instructions="This process is already the bounded Luna implementation worker; '
    'execute directly; do not delegate or re-run parent orientation; stay within the supplied '
    'scope/files; stop after requested proof."'
)
_LIVENESS_INTERVAL_SECONDS = 30.0
_LIVENESS_LINE = "codex-multiprovider: Luna worker active; no completion claimed.\n"


def _emit_liveness(stop_event: threading.Event) -> None:
    while not stop_event.wait(_LIVENESS_INTERVAL_SECONDS):
        try:
            sys.stderr.write(_LIVENESS_LINE)
            sys.stderr.flush()
        except (OSError, ValueError):
            return


def run(*, cwd: Path, prompt_file: Path | None) -> int:
    resolved_cwd = _resolve_cwd(cwd)
    prompt = _read_prompt(prompt_file)
    executable = _configured_executable()
    auth_file = _validated_auth_file()
    environment = os.environ.copy()
    environment.pop("CODEX_THREAD_ID", None)
    environment.pop("CODEX_CLI_PATH", None)

    with tempfile.TemporaryDirectory(
        prefix="codex-multiprovider-luna-", ignore_cleanup_errors=True
    ) as temporary_home:
        temporary_home_path = Path(temporary_home)
        temporary_home_path.chmod(0o700)
        auth_link = temporary_home_path / "auth.json"
        auth_link.symlink_to(auth_file)
        environment["CODEX_HOME"] = str(temporary_home_path)

        command = [
            str(executable),
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--strict-config",
            "--model",
            "gpt-5.6-luna",
            "--sandbox",
            "workspace-write",
            "--cd",
            str(resolved_cwd),
            "-c",
            'model_reasoning_effort="max"',
            "-c",
            'approval_policy="never"',
            "-c",
            'cli_auth_credentials_store="file"',
            "-c",
            LUNA_DEVELOPER_INSTRUCTIONS,
            "-c",
            "features.multi_agent=false",
            "-c",
            "features.memories=false",
            "-c",
            "features.apps=false",
            "-c",
            "features.plugins=false",
            "-c",
            "features.skill_search=false",
            "-c",
            "mcp_servers={}",
            "-c",
            "plugins={}",
            "-c",
            "apps._default.enabled=false",
            "-c",
            "project_doc_max_bytes=0",
            "-c",
            "skills.bundled.enabled=false",
            "-c",
            'web_search="disabled"',
            "-",
        ]
        stop_event = threading.Event()
        liveness_thread = threading.Thread(target=_emit_liveness, args=(stop_event,), daemon=True)
        liveness_thread.start()
        try:
            result = subprocess.run(
                command,
                input=prompt,
                cwd=resolved_cwd,
                env=environment,
                check=False,
            )
        finally:
            stop_event.set()
            liveness_thread.join()
        _verify_auth_link(auth_link, auth_file)
        return _shell_returncode(result.returncode)


def _resolve_cwd(cwd: Path) -> Path:
    try:
        resolved = cwd.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("worker cwd must be an existing directory") from error
    if not resolved.is_dir():
        raise ValueError("worker cwd must be an existing directory")
    return resolved


def _read_prompt(prompt_file: Path | None) -> bytes:
    try:
        if prompt_file is not None:
            prompt = prompt_file.expanduser().read_bytes()
        else:
            stream = getattr(sys.stdin, "buffer", sys.stdin)
            prompt = stream.read()
            if isinstance(prompt, str):
                prompt = prompt.encode("utf-8")
    except (OSError, UnicodeError) as error:
        raise ValueError("worker prompt could not be read") from error
    if not isinstance(prompt, bytes):
        raise ValueError("worker prompt could not be read")
    if not prompt:
        raise ValueError("worker prompt is empty")
    return prompt


def _configured_executable() -> Path:
    config = Config.load()
    if not config.real_codex:
        raise ValueError("real Codex executable is not configured")
    try:
        executable = Path(config.real_codex).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("configured real Codex executable is unavailable") from error
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("configured real Codex executable is unavailable")
    return executable


def _validated_auth_file() -> Path:
    source_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).expanduser()
    candidate = source_home / "auth.json"
    try:
        return validate_private_file(candidate)
    except SecurityError:
        raise
    except OSError as error:
        raise ValueError(f"private Codex auth.json is unavailable: {candidate}") from error
    except RuntimeError as error:
        raise ValueError(f"private Codex auth.json is unavailable: {candidate}") from error


def _verify_auth_link(auth_link: Path, auth_file: Path) -> None:
    try:
        if not auth_link.is_symlink() or os.readlink(auth_link) != str(auth_file):
            raise ValueError(
                "temporary Codex auth.json symlink was removed or replaced; refusing to continue"
            )
    except OSError as error:
        raise ValueError(
            "temporary Codex auth.json symlink was removed or replaced; refusing to continue"
        ) from error


def _shell_returncode(returncode: int) -> int:
    if returncode >= 0:
        return returncode
    return min(255, 128 + (-returncode))
