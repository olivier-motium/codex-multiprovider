from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from . import luna_worker as jobs
from .config import Config
from .security import SecurityError, validate_private_file

LUNA_DEVELOPER_INSTRUCTIONS = (
    'developer_instructions="This process is already the bounded Luna implementation worker; '
    'execute directly; do not delegate or re-run parent orientation; stay within the supplied '
    'scope/files; stop after requested proof."'
)
_PROCESS_POLL_SECONDS = 0.1


class _SignalState:
    def __init__(self) -> None:
        self.signal_number: int | None = None

    def __call__(self, signal_number: int, _frame: object) -> None:
        if self.signal_number is None:
            self.signal_number = signal_number


@dataclass(frozen=True)
class _RunResult:
    returncode: int
    interrupted_signal: int | None
    cancelled: bool = False


def _supervise(
    *, key: str, cwd: Path, prompt_fd: int, ack_fd: int, lock_fd: int
) -> int:
    resolved_cwd = jobs._resolve_cwd(cwd)
    if not jobs._KEY.fullmatch(key) or jobs._worktree_key(resolved_cwd) != key:
        return 2
    job_dir = jobs._job_directory(key)
    if not jobs._lock_fd_matches(lock_fd, jobs._lock_path(job_dir)):
        return 2
    ack_open = True
    handlers_installed = False
    previous_handlers: dict[int, object] = {}
    job_id: str | None = None
    value: dict[str, object] | None = None
    try:
        prompt = _read_prompt_fd(prompt_fd)
    finally:
        os.close(prompt_fd)
    try:
        supervisor_birth = jobs._process_birth(os.getpid())
        if supervisor_birth is None:
            raise RuntimeError("Luna supervisor process identity could not be verified")
        value = jobs._read_status(job_dir)
        job_id = str(value["job_id"])
        signal_state = _SignalState()
        previous_handlers = {
            signal.SIGTERM: signal.getsignal(signal.SIGTERM),
            signal.SIGINT: signal.getsignal(signal.SIGINT),
        }
        signal.signal(signal.SIGTERM, signal_state)
        signal.signal(signal.SIGINT, signal_state)
        handlers_installed = True
        value = dict(value)
        value.update(
            state="starting",
            supervisor_pid=os.getpid(),
            supervisor_birth=supervisor_birth,
        )
        jobs._write_status(job_dir, value)

        cancelled = jobs._cancel_requested(job_dir, job_id)
        if cancelled or signal_state.signal_number is not None:
            signal_number = signal_state.signal_number
            value = jobs._terminal_status(
                value,
                state="cancelled" if cancelled else "interrupted",
                exit_code=130 if cancelled else _shell_returncode(-int(signal_number)),
                signal_number=signal_number,
                reason="cancelled_before_spawn" if cancelled else "supervisor_signalled",
            )
            jobs._write_status(job_dir, value)
            os.close(ack_fd)
            ack_open = False
            return 0

        def child_started(
            process: subprocess.Popen[bytes], home_name: str, process_group: int
        ) -> str | None:
            nonlocal value
            identity = jobs._process_identity(process.pid)
            if identity is None and process.poll() is None:
                raise RuntimeError("Luna worker process identity could not be verified")
            if identity is not None and identity[1] != process_group:
                raise RuntimeError("Luna worker did not join its verified process group")
            worker_birth = None if identity is None else identity[0]
            assert value is not None
            value = dict(value)
            value.update(
                state="running",
                worker_pid=process.pid,
                worker_birth=worker_birth,
                home_name=home_name,
            )
            jobs._write_status(job_dir, value)
            return worker_birth

        def group_witness_started(
            witness_pid: int, witness_birth: str, home_name: str
        ) -> None:
            nonlocal value
            assert value is not None
            value = dict(value)
            value.update(
                group_witness_pid=witness_pid,
                group_witness_birth=witness_birth,
                home_name=home_name,
            )
            jobs._write_status(job_dir, value)

        def child_released() -> None:
            nonlocal ack_open
            os.close(ack_fd)
            ack_open = False

        result = _run_child(
            cwd=resolved_cwd,
            prompt=prompt,
            lock_fd=lock_fd,
            job_dir=job_dir,
            job_id=job_id,
            signal_state=signal_state,
            child_started=child_started,
            group_witness_started=group_witness_started,
            child_released=child_released,
        )
        if result.cancelled:
            state, reason = "cancelled", "cancelled"
        elif result.interrupted_signal is not None:
            state, reason = "interrupted", "supervisor_signalled"
        elif result.returncode == 0:
            state, reason = "succeeded", None
        else:
            state, reason = "failed", "worker_nonzero"
        value = jobs._terminal_status(
            value,
            state=state,
            exit_code=result.returncode,
            signal_number=result.interrupted_signal,
            reason=reason,
        )
        jobs._write_status(job_dir, value)
        if ack_open:
            os.close(ack_fd)
            ack_open = False
        return 0
    except BaseException:
        if value is not None:
            value = jobs._terminal_status(
                value,
                state="failed",
                exit_code=None,
                signal_number=None,
                reason="supervisor_error",
            )
            jobs._cleanup_job_home(job_dir, value)
            jobs._write_status(job_dir, value)
        return 2
    finally:
        if ack_open:
            with suppress(OSError):
                os.close(ack_fd)
        try:
            if job_id is not None:
                with suppress(ValueError):
                    jobs._remove_cancel_marker(job_dir, job_id)
        finally:
            with suppress(OSError):
                os.close(lock_fd)
            if handlers_installed:
                for signal_number, previous in previous_handlers.items():
                    signal.signal(signal_number, previous)


def _run_child(
    *,
    cwd: Path,
    prompt: bytes,
    lock_fd: int,
    job_dir: Path,
    job_id: str,
    signal_state: _SignalState,
    child_started: Callable[[subprocess.Popen[bytes], str, int], str | None],
    group_witness_started: Callable[[int, str, str], None],
    child_released: Callable[[], None],
) -> _RunResult:
    if jobs._cancel_requested(job_dir, job_id):
        return _RunResult(130, None, True)
    if signal_state.signal_number is not None:
        return _RunResult(
            _shell_returncode(-signal_state.signal_number), signal_state.signal_number
        )
    executable = _configured_executable()
    auth_file = _validated_auth_file()
    environment = _worker_environment()
    process: subprocess.Popen[bytes] | None = None
    worker_birth: str | None = None
    witness: subprocess.Popen[bytes] | None = None
    witness_birth: str | None = None
    witness_committed = False
    group_cleaned = False
    commit_read = commit_write = -1
    with tempfile.TemporaryDirectory(
        prefix="home-", dir=job_dir, ignore_cleanup_errors=True
    ) as temporary_home:
        temporary_home_path = Path(temporary_home)
        temporary_home_path.chmod(0o700)
        home_name = temporary_home_path.name
        auth_link = temporary_home_path / "auth.json"
        auth_link.symlink_to(auth_file)
        environment["CODEX_HOME"] = str(temporary_home_path)
        try:
            gate = jobs._open_spawn_gate(job_dir)
            try:
                if jobs._cancel_requested(job_dir, job_id):
                    return _RunResult(130, None, True)
                if signal_state.signal_number is not None:
                    return _RunResult(
                        _shell_returncode(-signal_state.signal_number),
                        signal_state.signal_number,
                    )
                commit_read, commit_write = os.pipe()
                witness = subprocess.Popen(
                    _witness_command(commit_read),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    cwd=cwd,
                    process_group=0,
                    close_fds=True,
                    pass_fds=(lock_fd, commit_read),
                )
                os.close(commit_read)
                commit_read = -1
                witness_birth = jobs._process_birth(witness.pid)
                if witness_birth is None or not jobs._same_process(
                    witness.pid, witness_birth, require_group_leader=True
                ):
                    raise RuntimeError("Luna worker group witness could not be verified")
                group_witness_started(witness.pid, witness_birth, home_name)
                os.write(commit_write, b"C")
                os.close(commit_write)
                commit_write = -1
                witness_committed = True
                if signal_state.signal_number is not None:
                    _terminate_process_group(
                        witness.pid,
                        signal_state.signal_number,
                        witness_birth,
                        None,
                        None,
                    )
                    group_cleaned = True
                    return _RunResult(
                        _shell_returncode(-signal_state.signal_number),
                        signal_state.signal_number,
                    )
                process = subprocess.Popen(
                    _codex_command(executable, cwd),
                    stdin=subprocess.PIPE,
                    cwd=cwd,
                    env=environment,
                    process_group=witness.pid,
                    close_fds=True,
                    pass_fds=(lock_fd,),
                )
                worker_birth = child_started(process, home_name, witness.pid)
                child_released()
            finally:
                for descriptor in (commit_read, commit_write):
                    if descriptor >= 0:
                        with suppress(OSError):
                            os.close(descriptor)
                gate.close()
            assert witness is not None
            assert witness_birth is not None
            assert process is not None
            pending_input: bytes | None = prompt
            cancelled = False
            interrupted_signal: int | None = None
            while process.poll() is None:
                if jobs._cancel_requested(job_dir, job_id):
                    cancelled = True
                    break
                if signal_state.signal_number is not None:
                    interrupted_signal = signal_state.signal_number
                    break
                try:
                    process.communicate(input=pending_input, timeout=_PROCESS_POLL_SECONDS)
                except subprocess.TimeoutExpired:
                    pending_input = None
            if cancelled:
                _terminate_process_group(
                    witness.pid,
                    signal.SIGTERM,
                    witness_birth,
                    worker_birth,
                    process,
                )
            elif interrupted_signal is not None:
                _terminate_process_group(
                    witness.pid,
                    interrupted_signal,
                    witness_birth,
                    worker_birth,
                    process,
                )
            else:
                _kill_remaining_process_group(witness.pid, witness_birth, process)
            group_cleaned = True
        except BaseException:
            if witness is not None and witness_committed and not group_cleaned:
                _terminate_process_group(
                    witness.pid,
                    signal.SIGKILL,
                    witness_birth,
                    worker_birth,
                    process,
                )
                group_cleaned = True
            raise
        finally:
            for descriptor in (commit_read, commit_write):
                if descriptor >= 0:
                    with suppress(OSError):
                        os.close(descriptor)
            if witness is not None:
                if not witness_committed:
                    try:
                        witness.wait(timeout=jobs._INTERRUPT_GRACE_SECONDS)
                    except subprocess.TimeoutExpired:
                        if witness_birth is not None:
                            jobs._signal_verified_process_group(
                                witness.pid, witness_birth, signal.SIGKILL
                            )
                        witness.wait()
                elif group_cleaned:
                    witness.wait()
        _verify_auth_link(auth_link, auth_file)
    if interrupted_signal is not None:
        return _RunResult(_shell_returncode(-interrupted_signal), interrupted_signal)
    if process is None or process.returncode is None:
        raise RuntimeError("Luna worker exited without a child status")
    return _RunResult(_shell_returncode(process.returncode), None, cancelled)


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
    except (OSError, RuntimeError) as error:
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


def _read_prompt_fd(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    while chunk := os.read(descriptor, 65536):
        chunks.append(chunk)
    prompt = b"".join(chunks)
    if not prompt:
        raise ValueError("worker prompt is empty")
    return prompt


def _witness_command(commit_fd: int) -> list[str]:
    return [
        sys.executable,
        "-m",
        "codex_multiprovider.luna_supervisor",
        "_witness",
        "--commit-fd",
        str(commit_fd),
    ]


def _group_witness(commit_fd: int) -> int:
    try:
        committed = os.read(commit_fd, 1) == b"C"
    finally:
        os.close(commit_fd)
    if not committed:
        return 0
    while True:
        signal.pause()


def _worker_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for name in (
        "CODEX_THREAD_ID",
        "CODEX_CLI_PATH",
        "CODEX_MULTIPROVIDER_HOME",
        "PYTHONPATH",
    ):
        environment.pop(name, None)
    return environment


def _codex_command(executable: Path, cwd: Path) -> list[str]:
    settings = (
        'model_reasoning_effort="max"',
        'approval_policy="never"',
        'cli_auth_credentials_store="file"',
        LUNA_DEVELOPER_INSTRUCTIONS,
        "features.multi_agent=false",
        "features.memories=false",
        "features.apps=false",
        "features.plugins=false",
        "features.skill_search=false",
        "mcp_servers={}",
        "plugins={}",
        "apps._default.enabled=false",
        "project_doc_max_bytes=0",
        "skills.bundled.enabled=false",
        'web_search="disabled"',
    )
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
        str(cwd),
    ]
    for setting in settings:
        command.extend(("-c", setting))
    return [*command, "-"]


def _terminate_process_group(
    process_group: int,
    signal_number: int,
    witness_birth: str | None,
    worker_birth: str | None,
    process: subprocess.Popen[bytes] | None,
) -> None:
    if witness_birth is None or not jobs._same_process(
        process_group, witness_birth, require_group_leader=True
    ):
        raise ValueError("Luna worker group witness could not be verified")
    if process is not None and worker_birth is not None:
        signalled = jobs._signal_verified_process(
            process.pid, worker_birth, process_group, signal_number
        )
        if signalled:
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=jobs._INTERRUPT_GRACE_SECONDS)
    jobs._signal_verified_process_group(process_group, witness_birth, signal.SIGKILL)
    if process is not None and process.poll() is None:
        process.wait(timeout=jobs._INTERRUPT_GRACE_SECONDS)
    if not jobs._wait_for_process_group_exit(
        process_group, jobs._INTERRUPT_GRACE_SECONDS, process
    ):
        raise RuntimeError("Luna worker process group did not exit after forced termination")


def _kill_remaining_process_group(
    process_group: int,
    witness_birth: str | None,
    process: subprocess.Popen[bytes],
) -> None:
    if not jobs._process_group_exists(process_group):
        return
    if witness_birth is None:
        raise ValueError("Luna worker group witness could not be verified")
    jobs._signal_verified_process_group(process_group, witness_birth, signal.SIGKILL)
    if not jobs._wait_for_process_group_exit(
        process_group, jobs._INTERRUPT_GRACE_SECONDS, process
    ):
        raise RuntimeError("Luna worker process group did not exit")


def _shell_returncode(returncode: int) -> int:
    if returncode >= 0:
        return returncode
    return min(255, 128 + (-returncode))


def _internal_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("_detach", "_supervise"):
        command = commands.add_parser(name, add_help=False)
        command.add_argument("--key", required=True)
        command.add_argument("--cwd", type=Path, required=True)
        command.add_argument("--prompt-fd", type=int, required=True)
        command.add_argument("--ack-fd", type=int, required=True)
        command.add_argument("--lock-fd", type=int, required=True)
    witness = commands.add_parser("_witness", add_help=False)
    witness.add_argument("--commit-fd", type=int, required=True)
    return parser


def _internal_main(argv: list[str] | None = None) -> int:
    args = _internal_parser().parse_args(argv)
    if args.command == "_witness":
        return _group_witness(args.commit_fd)
    if args.command == "_detach":
        try:
            subprocess.Popen(
                jobs._runner_command(
                    "_supervise",
                    key=args.key,
                    cwd=args.cwd,
                    prompt_fd=args.prompt_fd,
                    ack_fd=args.ack_fd,
                    lock_fd=args.lock_fd,
                ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
                pass_fds=(args.prompt_fd, args.ack_fd, args.lock_fd),
            )
        except OSError:
            return 2
        return 0
    return _supervise(
        key=args.key,
        cwd=args.cwd,
        prompt_fd=args.prompt_fd,
        ack_fd=args.ack_fd,
        lock_fd=args.lock_fd,
    )


if __name__ == "__main__":
    raise SystemExit(_internal_main())
