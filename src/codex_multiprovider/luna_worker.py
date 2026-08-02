from __future__ import annotations

import ctypes
import fcntl
import hashlib
import os
import re
import secrets
import select
import shutil
import signal
import subprocess
import sys
import time
from contextlib import suppress
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import BinaryIO

from .paths import runtime_root
from .security import (
    SecurityError,
    atomic_json,
    ensure_private_directory,
    read_json,
    validate_private_file,
)

_INTERRUPT_GRACE_SECONDS = 1.0
_PROCESS_GROUP_POLL_SECONDS = 0.01
_DETACH_HANDOFF_SECONDS = 5.0
_START_ACK_SECONDS = 10.0
_JOB_SCHEMA = 2
_KEY = re.compile(r"^[0-9a-f]{64}$")
_JOB_ID = re.compile(r"^[0-9a-f]{32}$")
_HOME_NAME = re.compile(r"^home-[a-z0-9_-]+$")
_PROMPT_FILE_ERROR = "prompt file must be an existing owner-only regular file; chmod 600"
_PROMPT_WORKTREE_ERROR = (
    "prompt file must be outside the worker cwd; move it outside --cwd"
)
_TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled", "interrupted"})
_KNOWN_STATES = _TERMINAL_STATES | frozenset({"starting", "running", "orphaned"})


class _ProcBsdInfo(ctypes.Structure):
    _fields_ = [
        ("flags", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
        ("xstatus", ctypes.c_uint32),
        ("pid", ctypes.c_uint32),
        ("ppid", ctypes.c_uint32),
        ("uid", ctypes.c_uint32),
        ("gid", ctypes.c_uint32),
        ("ruid", ctypes.c_uint32),
        ("rgid", ctypes.c_uint32),
        ("svuid", ctypes.c_uint32),
        ("svgid", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32),
        ("command", ctypes.c_char * 16),
        ("name", ctypes.c_char * 32),
        ("nfiles", ctypes.c_uint32),
        ("process_group", ctypes.c_uint32),
        ("job_control", ctypes.c_uint32),
        ("terminal_device", ctypes.c_uint32),
        ("terminal_group", ctypes.c_uint32),
        ("nice", ctypes.c_int32),
        ("started_seconds", ctypes.c_uint64),
        ("started_microseconds", ctypes.c_uint64),
    ]


def start(*, cwd: Path, prompt_file: Path | None) -> dict[str, object]:
    resolved_cwd = _resolve_cwd(cwd)
    if prompt_file is None:
        raise ValueError("worker luna start requires --prompt-file")
    prompt = _read_prompt(prompt_file, resolved_cwd)
    key = _worktree_key(resolved_cwd)
    job_dir = _job_directory(key)
    lock = _open_job_lock(job_dir, required=True)
    assert lock is not None
    job_id = secrets.token_hex(16)
    intermediate: subprocess.Popen[bytes] | None = None
    prompt_read = prompt_write = ack_read = ack_write = -1
    handoff_complete = False
    try:
        gate = _open_spawn_gate(job_dir)
        try:
            existing = _read_status_optional(job_dir)
            if existing is not None and existing["state"] not in _TERMINAL_STATES:
                raise ValueError(
                    "previous Luna job lacks terminal handback; run worker luna status "
                    "--cwd for reconciliation and inspect the preserved diff"
                )
            with suppress(FileNotFoundError):
                _cancel_path(job_dir).unlink()
            _write_status(job_dir, _initial_status(key, job_id))
        finally:
            gate.close()
        prompt_read, prompt_write = os.pipe()
        ack_read, ack_write = os.pipe()
        intermediate = subprocess.Popen(
            _runner_command(
                "_detach",
                key=key,
                cwd=resolved_cwd,
                prompt_fd=prompt_read,
                ack_fd=ack_write,
                lock_fd=lock.fileno(),
            ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_internal_environment(),
            start_new_session=True,
            close_fds=True,
            pass_fds=(prompt_read, ack_write, lock.fileno()),
        )
        os.close(prompt_read)
        prompt_read = -1
        os.close(ack_write)
        ack_write = -1
        with os.fdopen(prompt_write, "wb", closefd=True) as stream:
            prompt_write = -1
            stream.write(prompt)
            stream.flush()
        try:
            detached_status = intermediate.wait(timeout=_DETACH_HANDOFF_SECONDS)
        except subprocess.TimeoutExpired as error:
            intermediate.kill()
            intermediate.wait()
            raise ValueError("Luna detached-owner handoff did not complete") from error
        if detached_status != 0:
            raise ValueError("Luna detached owner could not be created")
        handoff_complete = True
    except BaseException:
        if intermediate is not None and intermediate.poll() is None:
            intermediate.kill()
            intermediate.wait()
        raise
    finally:
        for descriptor in (prompt_read, prompt_write, ack_write):
            if descriptor >= 0:
                with suppress(OSError):
                    os.close(descriptor)
        if not handoff_complete and ack_read >= 0:
            with suppress(OSError):
                os.close(ack_read)
            ack_read = -1
        lock.close()

    try:
        readable, _, _ = select.select([ack_read], [], [], _START_ACK_SECONDS)
        if readable:
            os.read(ack_read, 1)
    finally:
        os.close(ack_read)
    return status(cwd=resolved_cwd)


def status(*, cwd: Path) -> dict[str, object]:
    resolved_cwd = _resolve_cwd(cwd)
    key = _worktree_key(resolved_cwd)
    job_dir = _job_directory(key, create=False)
    return _public_status(_reconcile_status(job_dir))


def _reconcile_status(job_dir: Path) -> dict[str, object]:
    lock = _open_job_lock(job_dir, required=False)
    if lock is not None:
        return _reconcile_free_lock(job_dir, lock)

    value = _read_status(job_dir)
    if value["state"] in _TERMINAL_STATES:
        return value
    if (
        value["state"] != "starting" or value.get("supervisor_pid") is not None
    ) and not _same_process(value.get("supervisor_pid"), value.get("supervisor_birth")):
        lock = _open_job_lock(job_dir, required=False)
        if lock is not None:
            return _reconcile_free_lock(job_dir, lock)
        value = _read_status(job_dir)
        if value["state"] in _TERMINAL_STATES or _same_process(
            value.get("supervisor_pid"), value.get("supervisor_birth")
        ):
            return value
        value = {**value, "state": "orphaned", "reason": "supervisor_lost"}
        _write_status(job_dir, value)
    return value


def _reconcile_free_lock(job_dir: Path, lock: BinaryIO) -> dict[str, object]:
    try:
        value = _read_status(job_dir)
        if value["state"] in _TERMINAL_STATES:
            return value
        value = _terminal_status(
            value,
            state="interrupted",
            exit_code=None,
            signal_number=None,
            reason="owner_lost",
        )
        _cleanup_job_home(job_dir, value)
        _write_status(job_dir, value)
        return value
    finally:
        lock.close()


def cancel(*, cwd: Path) -> dict[str, object]:
    resolved_cwd = _resolve_cwd(cwd)
    key = _worktree_key(resolved_cwd)
    job_dir = _job_directory(key, create=False)
    gate = _open_spawn_gate(job_dir)
    try:
        value = _reconcile_status(job_dir)
        if value["state"] in _TERMINAL_STATES:
            return _public_status(value)
        job_id = str(value["job_id"])
        atomic_json(_cancel_path(job_dir), {"schema": _JOB_SCHEMA, "job_id": job_id})
    finally:
        gate.close()
    value = _reconcile_status(job_dir)
    if value["job_id"] != job_id:
        raise ValueError("Luna job changed before cancellation; no process was signalled")
    if value["state"] in _TERMINAL_STATES:
        return _public_status(value)
    if value["state"] == "orphaned":
        return _public_status(_cancel_orphan(job_dir, value))
    return {
        **_public_status(value),
        "state": "cancel_requested",
    }


def _cancel_orphan(job_dir: Path, value: dict[str, object]) -> dict[str, object]:
    job_id = str(value["job_id"])
    if not _cancel_requested(job_dir, job_id):
        raise ValueError("orphaned Luna cancellation marker does not match the current job")
    witness_pid = value.get("group_witness_pid")
    witness_birth = value.get("group_witness_birth")
    if (
        not isinstance(witness_pid, int)
        or witness_pid <= 0
        or not isinstance(witness_birth, str)
        or not _same_process(witness_pid, witness_birth, require_group_leader=True)
    ):
        raise ValueError("orphaned Luna worker identity could not be verified; refusing to signal")
    process_group = witness_pid
    worker_pid = value.get("worker_pid")
    worker_birth = value.get("worker_birth")
    if (
        isinstance(worker_pid, int)
        and isinstance(worker_birth, str)
        and _process_identity(worker_pid) == (worker_birth, process_group)
    ):
        _signal_verified_process(worker_pid, worker_birth, process_group, signal.SIGTERM)
        _wait_for_process_exit(worker_pid, worker_birth, _INTERRUPT_GRACE_SECONDS)
    _signal_verified_process_group(process_group, witness_birth, signal.SIGKILL)
    if not _wait_for_process_group_exit(process_group, _INTERRUPT_GRACE_SECONDS):
        raise ValueError("orphaned Luna worker process group did not exit")
    lock = _wait_for_job_lock(job_dir, _INTERRUPT_GRACE_SECONDS)
    if lock is None:
        raise ValueError("orphaned Luna owner lock remains held after process-group exit")
    try:
        current = _read_status(job_dir)
        if current["job_id"] != job_id:
            raise ValueError("Luna job changed during orphan cancellation")
        if current["state"] in _TERMINAL_STATES:
            return current
        if current["state"] != "orphaned":
            raise ValueError("Luna orphan state changed during cancellation")
        updated = _terminal_status(
            current,
            state="cancelled",
            exit_code=143,
            signal_number=int(signal.SIGTERM),
            reason="cancelled_orphan",
        )
        _cleanup_job_home(job_dir, updated)
        _remove_cancel_marker(job_dir, job_id)
        _write_status(job_dir, updated)
        return updated
    finally:
        lock.close()


def _resolve_cwd(cwd: Path) -> Path:
    try:
        resolved = cwd.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("worker cwd must be an existing directory") from error
    if not resolved.is_dir():
        raise ValueError("worker cwd must be an existing directory")
    return resolved


def _read_prompt(prompt_file: Path, resolved_cwd: Path) -> bytes:
    try:
        resolved_prompt = validate_private_file(prompt_file)
        if resolved_cwd == resolved_prompt or resolved_cwd in resolved_prompt.parents:
            raise ValueError(_PROMPT_WORKTREE_ERROR)
        prompt = resolved_prompt.read_bytes()
    except ValueError:
        raise
    except (SecurityError, OSError, RuntimeError, UnicodeError) as error:
        raise ValueError(_PROMPT_FILE_ERROR) from error
    if not prompt:
        raise ValueError("worker prompt is empty")
    return prompt


def _worktree_key(cwd: Path) -> str:
    return hashlib.sha256(os.fsencode(str(cwd))).hexdigest()


def _jobs_root() -> Path:
    return ensure_private_directory(runtime_root() / "luna-jobs").resolve(strict=True)


def _job_directory(key: str, *, create: bool = True) -> Path:
    if not _KEY.fullmatch(key):
        raise ValueError("invalid Luna worktree key")
    path = _jobs_root() / key
    if create:
        return ensure_private_directory(path)
    try:
        resolved = path.resolve(strict=True)
    except OSError as error:
        raise ValueError("no Luna job exists for this cwd") from error
    if resolved != path or not resolved.is_dir():
        raise ValueError("invalid Luna job directory")
    return resolved


def _status_path(job_dir: Path) -> Path:
    return job_dir / "status.json"


def _lock_path(job_dir: Path) -> Path:
    return job_dir / "owner.lock"


def _cancel_path(job_dir: Path) -> Path:
    return job_dir / "cancel"


def _spawn_lock_path(job_dir: Path) -> Path:
    return job_dir / "spawn.lock"


def _cancel_requested(job_dir: Path, job_id: str) -> bool:
    try:
        marker = read_json(validate_private_file(_cancel_path(job_dir)))
    except FileNotFoundError:
        return False
    except (OSError, SecurityError) as error:
        raise ValueError("Luna cancellation marker is unavailable or unsafe") from error
    if marker.get("schema") != _JOB_SCHEMA or not _JOB_ID.fullmatch(
        str(marker.get("job_id", ""))
    ):
        raise ValueError("Luna cancellation marker is invalid")
    return marker["job_id"] == job_id


def _remove_cancel_marker(job_dir: Path, job_id: str) -> None:
    if _cancel_requested(job_dir, job_id):
        with suppress(FileNotFoundError):
            _cancel_path(job_dir).unlink()


def _open_job_lock(job_dir: Path, *, required: bool) -> BinaryIO | None:
    path = _lock_path(job_dir)
    handle = path.open("a+b")
    os.chmod(path, 0o600)
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        handle.close()
        if required:
            raise ValueError(
                "a Luna worker already owns this cwd; run worker luna status --cwd"
            ) from error
        return None
    return handle


def _open_spawn_gate(job_dir: Path) -> BinaryIO:
    path = _spawn_lock_path(job_dir)
    handle = path.open("a+b")
    os.chmod(path, 0o600)
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    return handle


def _wait_for_job_lock(job_dir: Path, timeout: float) -> BinaryIO | None:
    deadline = time.monotonic() + timeout
    while True:
        lock = _open_job_lock(job_dir, required=False)
        if lock is not None:
            return lock
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(_PROCESS_GROUP_POLL_SECONDS, remaining))


def _lock_fd_matches(descriptor: int, path: Path) -> bool:
    try:
        left = os.fstat(descriptor)
        right = path.stat()
    except OSError:
        return False
    return (left.st_dev, left.st_ino) == (right.st_dev, right.st_ino)


def _initial_status(key: str, job_id: str) -> dict[str, object]:
    return {
        "schema": _JOB_SCHEMA,
        "worktree_key": key,
        "job_id": job_id,
        "state": "starting",
        "started_at": _now(),
        "finished_at": None,
        "exit_code": None,
        "signal": None,
        "reason": None,
        "supervisor_pid": None,
        "supervisor_birth": None,
        "worker_pid": None,
        "worker_birth": None,
        "group_witness_pid": None,
        "group_witness_birth": None,
        "home_name": None,
    }


def _terminal_status(
    value: dict[str, object],
    *,
    state: str,
    exit_code: int | None,
    signal_number: int | None,
    reason: str | None,
) -> dict[str, object]:
    updated = dict(value)
    updated.update(
        {
            "state": state,
            "finished_at": _now(),
            "exit_code": exit_code,
            "signal": signal_number,
            "reason": reason,
        }
    )
    return updated


def _write_status(job_dir: Path, value: dict[str, object]) -> None:
    atomic_json(_status_path(job_dir), value)


def _read_status_optional(job_dir: Path) -> dict[str, object] | None:
    if not _status_path(job_dir).exists():
        return None
    return _read_status(job_dir)


def _read_status(job_dir: Path) -> dict[str, object]:
    try:
        value = read_json(validate_private_file(_status_path(job_dir)))
    except (OSError, SecurityError) as error:
        raise ValueError("Luna job status is unavailable or unsafe") from error
    if (
        value.get("schema") != _JOB_SCHEMA
        or not isinstance(value.get("worktree_key"), str)
        or not _KEY.fullmatch(str(value["worktree_key"]))
        or not _JOB_ID.fullmatch(str(value.get("job_id", "")))
        or value.get("state") not in _KNOWN_STATES
    ):
        raise ValueError("Luna job status is invalid")
    return value


def _public_status(value: dict[str, object]) -> dict[str, object]:
    return {
        "state": value["state"],
        "started_at": value.get("started_at"),
        "finished_at": value.get("finished_at"),
        "exit_code": value.get("exit_code"),
        "signal": value.get("signal"),
        "reason": value.get("reason"),
    }


def _cleanup_job_home(job_dir: Path, value: dict[str, object]) -> None:
    home_name = value.get("home_name")
    if not isinstance(home_name, str) or not _HOME_NAME.fullmatch(home_name):
        return
    candidate = job_dir / home_name
    if candidate.parent != job_dir:
        return
    shutil.rmtree(candidate, ignore_errors=True)


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@cache
def _libproc() -> ctypes.CDLL:
    library = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    library.proc_pidinfo.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    library.proc_pidinfo.restype = ctypes.c_int
    return library


def _process_identity(pid: int) -> tuple[str, int] | None:
    try:
        info = _ProcBsdInfo()
        size = ctypes.sizeof(info)
        result = _libproc().proc_pidinfo(pid, 3, 0, ctypes.byref(info), size)
    except (AttributeError, OSError):
        return None
    if result != size or info.pid != pid:
        return None
    return (
        f"{info.started_seconds}:{info.started_microseconds}",
        int(info.process_group),
    )


def _process_birth(pid: int) -> str | None:
    identity = _process_identity(pid)
    return None if identity is None else identity[0]


def _same_process(
    pid: object, birth: object, *, require_group_leader: bool = False
) -> bool:
    if not isinstance(pid, int) or pid <= 0 or not isinstance(birth, str) or not birth:
        return False
    identity = _process_identity(pid)
    if identity is None or identity[0] != birth:
        return False
    return not require_group_leader or identity[1] == pid


def _runner_command(
    mode: str, *, key: str, cwd: Path, prompt_fd: int, ack_fd: int, lock_fd: int
) -> list[str]:
    if mode not in {"_detach", "_supervise"}:
        raise ValueError("invalid Luna supervisor mode")
    return [
        sys.executable,
        "-m",
        "codex_multiprovider.luna_supervisor",
        mode,
        "--key",
        key,
        "--cwd",
        str(cwd),
        "--prompt-fd",
        str(prompt_fd),
        "--ack-fd",
        str(ack_fd),
        "--lock-fd",
        str(lock_fd),
    ]


def _internal_environment() -> dict[str, str]:
    environment = os.environ.copy()
    package_root = str(Path(__file__).resolve().parents[1])
    current = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = (
        package_root if not current else os.pathsep.join((package_root, current))
    )
    return environment


def _process_group_exists(process_group: int) -> bool:
    try:
        os.killpg(process_group, 0)
    except (PermissionError, ProcessLookupError):
        return False
    return True


def _signal_verified_process_group(
    process_group: int, birth: str, signal_number: int
) -> None:
    if not _same_process(process_group, birth, require_group_leader=True):
        raise ValueError("Luna worker identity changed; refusing to signal its process group")
    try:
        os.killpg(process_group, signal_number)
    except ProcessLookupError:
        return
    except PermissionError as error:
        raise ValueError("Luna worker process group could not be signalled safely") from error


def _signal_verified_process(
    pid: int, birth: str, process_group: int, signal_number: int
) -> bool:
    if _process_identity(pid) != (birth, process_group):
        return False
    try:
        os.kill(pid, signal_number)
    except ProcessLookupError:
        return False
    except PermissionError as error:
        raise ValueError("Luna worker could not be signalled safely") from error
    return True


def _wait_for_process_exit(pid: int, birth: str, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while _process_birth(pid) == birth:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(_PROCESS_GROUP_POLL_SECONDS, remaining))
    return True


def _wait_for_process_group_exit(
    process_group: int,
    timeout: float,
    process: subprocess.Popen[bytes] | None = None,
) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        if process is not None:
            process.poll()
        if not _process_group_exists(process_group):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(_PROCESS_GROUP_POLL_SECONDS, remaining))
