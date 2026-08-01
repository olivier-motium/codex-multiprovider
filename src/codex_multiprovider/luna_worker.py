from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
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
_INTERRUPT_GRACE_SECONDS = 1.0
_PROCESS_GROUP_POLL_SECONDS = 0.01
_PROMPT_FILE_ERROR = "prompt file must be an existing owner-only regular file; chmod 600"
_PROMPT_WORKTREE_ERROR = (
    "prompt file must be outside the worker cwd; move it outside --cwd"
)


class _ParentInterrupt(BaseException):
    def __init__(self, signal_number: int) -> None:
        super().__init__(signal_number)
        self.signal_number = signal_number


class _OneShotParentInterrupt:
    def __init__(self) -> None:
        self.signal_number: int | None = None
        self._raises = True

    def record_only(self) -> None:
        self._raises = False

    def __call__(self, signal_number: int, _frame: object) -> None:
        if self.signal_number is not None:
            return
        self.signal_number = signal_number
        if self._raises:
            raise _ParentInterrupt(signal_number)


def _emit_liveness(stop_event: threading.Event) -> None:
    while not stop_event.wait(_LIVENESS_INTERVAL_SECONDS):
        try:
            sys.stderr.write(_LIVENESS_LINE)
            sys.stderr.flush()
        except (OSError, ValueError):
            return


def _process_group_exists(process_group: int) -> bool:
    try:
        os.killpg(process_group, 0)
    except (PermissionError, ProcessLookupError):
        return False
    return True


def _signal_process_group(process_group: int, signal_number: int) -> None:
    with suppress(PermissionError, ProcessLookupError):
        os.killpg(process_group, signal_number)


def _wait_for_process_group_exit(
    process: subprocess.Popen[bytes], process_group: int, timeout: float
) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        process.poll()
        if not _process_group_exists(process_group):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(_PROCESS_GROUP_POLL_SECONDS, remaining))


def _terminate_process_group(
    process: subprocess.Popen[bytes], signal_number: int
) -> None:
    process_group = process.pid
    _signal_process_group(process_group, signal_number)
    if _wait_for_process_group_exit(process, process_group, _INTERRUPT_GRACE_SECONDS):
        return
    _signal_process_group(process_group, signal.SIGKILL)
    try:
        process.wait(timeout=_INTERRUPT_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    _wait_for_process_group_exit(process, process_group, _INTERRUPT_GRACE_SECONDS)


def _kill_remaining_process_group(process: subprocess.Popen[bytes]) -> None:
    process_group = process.pid
    if not _process_group_exists(process_group):
        return
    _signal_process_group(process_group, signal.SIGKILL)
    if not _wait_for_process_group_exit(
        process, process_group, _INTERRUPT_GRACE_SECONDS
    ):
        raise RuntimeError("Luna worker process group did not exit")


def run(*, cwd: Path, prompt_file: Path | None) -> int:
    resolved_cwd = _resolve_cwd(cwd)
    prompt = _read_prompt(prompt_file, resolved_cwd)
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
        previous_handlers = {
            signal.SIGTERM: signal.getsignal(signal.SIGTERM),
            signal.SIGINT: signal.getsignal(signal.SIGINT),
        }
        parent_interrupt = _OneShotParentInterrupt()
        stop_event = threading.Event()
        liveness_thread = threading.Thread(target=_emit_liveness, args=(stop_event,), daemon=True)
        interrupted_signal: int | None = None
        result_returncode: int | None = None
        process: subprocess.Popen[bytes] | None = None
        try:
            signal.signal(signal.SIGTERM, parent_interrupt)
            signal.signal(signal.SIGINT, parent_interrupt)
            liveness_thread.start()
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                cwd=resolved_cwd,
                env=environment,
                start_new_session=True,
            )
            process.communicate(input=prompt)
            result_returncode = process.returncode
            _kill_remaining_process_group(process)
        except _ParentInterrupt as interruption:
            interrupted_signal = interruption.signal_number
            if process is not None:
                _terminate_process_group(process, interrupted_signal)
        except BaseException:
            if process is not None:
                _terminate_process_group(process, signal.SIGKILL)
            raise
        finally:
            parent_interrupt.record_only()
            stop_event.set()
            if liveness_thread.ident is not None:
                liveness_thread.join()
            signal.signal(signal.SIGTERM, previous_handlers[signal.SIGTERM])
            signal.signal(signal.SIGINT, previous_handlers[signal.SIGINT])
        _verify_auth_link(auth_link, auth_file)
        if interrupted_signal is None:
            interrupted_signal = parent_interrupt.signal_number
        if interrupted_signal is not None:
            return _shell_returncode(-interrupted_signal)
        if result_returncode is None:
            raise RuntimeError("Luna worker exited without a child status")
        return _shell_returncode(result_returncode)


def _resolve_cwd(cwd: Path) -> Path:
    try:
        resolved = cwd.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("worker cwd must be an existing directory") from error
    if not resolved.is_dir():
        raise ValueError("worker cwd must be an existing directory")
    return resolved


def _read_prompt(prompt_file: Path | None, resolved_cwd: Path) -> bytes:
    try:
        if prompt_file is not None:
            resolved_prompt = validate_private_file(prompt_file)
            if resolved_cwd == resolved_prompt or resolved_cwd in resolved_prompt.parents:
                raise ValueError(_PROMPT_WORKTREE_ERROR)
            prompt = resolved_prompt.read_bytes()
        else:
            stream = getattr(sys.stdin, "buffer", sys.stdin)
            prompt = stream.read()
            if isinstance(prompt, str):
                prompt = prompt.encode("utf-8")
    except ValueError:
        raise
    except (SecurityError, OSError, RuntimeError, UnicodeError) as error:
        if prompt_file is not None:
            raise ValueError(_PROMPT_FILE_ERROR) from error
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
