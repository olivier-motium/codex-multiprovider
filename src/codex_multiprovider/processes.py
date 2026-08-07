from __future__ import annotations

import os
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
