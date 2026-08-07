from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .paths import runtime_root


@dataclass(frozen=True)
class ProcessRow:
    pid: int
    ppid: int
    pgid: int
    command: str


def parse_process_table(processes: str) -> tuple[ProcessRow, ...]:
    rows: list[ProcessRow] = []
    for line in processes.splitlines():
        fields = line.strip().split(maxsplit=3)
        if len(fields) != 4:
            continue
        try:
            pid, ppid, pgid = (int(value) for value in fields[:3])
        except ValueError:
            continue
        rows.append(ProcessRow(pid=pid, ppid=ppid, pgid=pgid, command=fields[3]))
    return tuple(rows)


def stale_desktop_processes(
    processes: str,
    *,
    real_codex: str,
    current_pid: int | None = None,
) -> tuple[ProcessRow, ...]:
    """Return exact app/runtime processes abandoned after their desktop parent exited."""
    current = os.getpid() if current_pid is None else current_pid
    chronicle = str(Path(real_codex).with_name("codex_chronicle"))
    worker = str(runtime_root() / "worker" / "claude_worker.mjs")
    stale: list[ProcessRow] = []
    for row in parse_process_table(processes):
        if row.pid == current or row.ppid != 1:
            continue
        is_runtime_orphan = (
            "-m codex_multiprovider.mux" in row.command
            or (row.command.startswith(real_codex) and " app-server" in row.command)
            or worker in row.command
            or row.command.startswith(chronicle)
        )
        if is_runtime_orphan:
            stale.append(row)
    return tuple(stale)


def reap_stale_desktop_processes(real_codex: str) -> tuple[int, ...]:
    """Boundedly terminate only verified PID-1 desktop/runtime orphans."""
    try:
        result = subprocess.run(
            ["/bin/ps", "-axo", "pid=,ppid=,pgid=,command="],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return ()
    stale = stale_desktop_processes(result.stdout, real_codex=real_codex)
    if not stale:
        return ()
    for row in stale:
        _signal_stale(row, signal.SIGTERM)
    deadline = time.monotonic() + 1
    survivors = list(stale)
    while survivors and time.monotonic() < deadline:
        time.sleep(0.05)
        survivors = [row for row in survivors if _process_exists(row.pid)]
    for row in survivors:
        _signal_stale(row, signal.SIGKILL)
    return tuple(row.pid for row in stale)


def _signal_stale(row: ProcessRow, signum: signal.Signals) -> None:
    try:
        if row.command.startswith(("/Applications/ChatGPT.app/", "/Applications/Codex.app/")):
            os.kill(row.pid, signum)
        elif row.pgid == row.pid:
            os.killpg(row.pgid, signum)
        else:
            os.kill(row.pid, signum)
    except ProcessLookupError:
        pass


def _process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
