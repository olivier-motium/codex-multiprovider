from __future__ import annotations

import base64
import json
import os
import signal
import stat
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path

import pytest

from codex_multiprovider import luna_supervisor, luna_worker
from codex_multiprovider.cli import parser
from codex_multiprovider.config import Config


def _fake_codex(root: Path, name: str = "codex-fake") -> Path:
    stubborn_child = root / "stubborn-child.py"
    stubborn_child.write_text(
        "import pathlib\n"
        "import signal\n"
        "import sys\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        "pathlib.Path(sys.argv[1]).write_text('ready', encoding='utf-8')\n"
        "while True:\n"
        "    signal.pause()\n",
        encoding="utf-8",
    )
    executable = root / name
    executable.write_text(
        f"#!{sys.executable}\n"
        "import base64\n"
        "import json\n"
        "import os\n"
        "import pathlib\n"
        "import signal\n"
        "import stat\n"
        "import subprocess\n"
        "import sys\n"
        "import time\n"
        "\n"
        "home = pathlib.Path(os.environ['CODEX_HOME'])\n"
        "auth = home / 'auth.json'\n"
        "prompt = sys.stdin.buffer.read()\n"
        "term_marker = os.environ.get('LUNA_TERM_MARKER')\n"
        "if term_marker:\n"
        "    def handle_term(_signal, _frame):\n"
        "        pathlib.Path(term_marker).write_text('term')\n"
        "        raise SystemExit(0)\n"
        "    signal.signal(signal.SIGTERM, handle_term)\n"
        "grandchild = None\n"
        "grandchild_ready = os.environ.get('LUNA_GRANDCHILD_READY')\n"
        "if grandchild_ready:\n"
        "    grandchild = subprocess.Popen(\n"
        "        [sys.executable, os.environ['LUNA_STUBBORN_CHILD'], grandchild_ready]\n"
        "    )\n"
        "    while not pathlib.Path(grandchild_ready).exists():\n"
        "        time.sleep(0.01)\n"
        "snapshot = {\n"
        "    'argv': sys.argv,\n"
        "    'env_keys': sorted(os.environ),\n"
        "    'codex_home_env': os.environ.get('CODEX_HOME'),\n"
        "    'codex_thread_id': os.environ.get('CODEX_THREAD_ID'),\n"
        "    'codex_cli_path': os.environ.get('CODEX_CLI_PATH'),\n"
        "    'prompt_marker_in_env': any(\n"
        "        'prompt-only-marker' in value for value in os.environ.values()\n"
        "    ),\n"
        "    'cwd': os.getcwd(),\n"
        "    'home': str(home),\n"
        "    'home_mode': stat.S_IMODE(home.stat().st_mode),\n"
        "    'entries': sorted(item.name for item in home.iterdir()),\n"
        "    'auth_is_symlink': auth.is_symlink(),\n"
        "    'auth_target': os.readlink(auth) if auth.is_symlink() else None,\n"
        "    'prompt': base64.b64encode(prompt).decode('ascii'),\n"
        "    'pid': os.getpid(),\n"
        "    'grandchild_pid': grandchild.pid if grandchild else None,\n"
        "}\n"
        "pathlib.Path(os.environ['LUNA_TRACE']).write_text(\n"
        "    json.dumps(snapshot, sort_keys=True), encoding='utf-8'\n"
        ")\n"
        "ready = os.environ.get('LUNA_READY_BARRIER')\n"
        "if ready:\n"
        "    pathlib.Path(ready).write_text('ready', encoding='utf-8')\n"
        "release = os.environ.get('LUNA_READY_RELEASE')\n"
        "while release and not pathlib.Path(release).exists():\n"
        "    time.sleep(0.01)\n"
        "if os.environ.get('LUNA_REMOVE_AUTH'):\n"
        "    auth.unlink()\n"
        "if os.environ.get('LUNA_REPLACE_AUTH'):\n"
        "    auth.unlink()\n"
        "    auth.write_text('replacement', encoding='utf-8')\n"
        "signal_number = os.environ.get('LUNA_SIGNAL')\n"
        "if signal_number:\n"
        "    os.kill(os.getpid(), int(signal_number))\n"
        "raise SystemExit(int(os.environ.get('LUNA_EXIT', '0')))\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    return executable


def _prepare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, Path, Path, Path]:
    fake = _fake_codex(tmp_path)
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(tmp_path / "state"))
    Config(real_codex=str(fake)).save()
    source_home = tmp_path / "source-codex-home"
    source_home.mkdir(mode=0o700)
    auth_file = source_home / "auth.json"
    auth_file.write_bytes(b'{"synthetic":true}\n')
    auth_file.chmod(0o600)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    trace = tmp_path / "trace.json"
    monkeypatch.setenv("CODEX_HOME", str(source_home))
    monkeypatch.setenv("CODEX_THREAD_ID", "must-not-pass")
    monkeypatch.setenv("CODEX_CLI_PATH", "must-not-pass")
    monkeypatch.setenv("LUNA_TRACE", str(trace))
    monkeypatch.setenv("LUNA_STUBBORN_CHILD", str(tmp_path / "stubborn-child.py"))
    return fake, workspace, source_home, auth_file, trace


def _private_prompt(path: Path, content: bytes = b"valid prompt") -> Path:
    path.write_bytes(content)
    path.chmod(0o600)
    return path


def _wait_until(predicate: object, description: str, timeout: float = 8.0) -> None:
    assert callable(predicate)
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail(f"timed out waiting for {description}")
        time.sleep(0.01)


def _wait_terminal(workspace: Path) -> dict[str, object]:
    result: dict[str, object] = {}

    def terminal() -> bool:
        nonlocal result
        result = luna_worker.status(cwd=workspace)
        return result["state"] in luna_worker._TERMINAL_STATES

    _wait_until(terminal, "terminal Luna status")
    return result


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _job_dir(workspace: Path) -> Path:
    resolved = workspace.resolve(strict=True)
    return luna_worker._job_directory(luna_worker._worktree_key(resolved), create=False)


def _record(trace: Path) -> dict[str, object]:
    return json.loads(trace.read_text(encoding="utf-8"))


def test_detached_job_preserves_exact_isolation_and_large_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, workspace, _, auth_file, trace = _prepare(tmp_path, monkeypatch)
    prompt = b"prompt-only-marker\x00" + (b"x" * 131_072)
    prompt_file = _private_prompt(tmp_path / "prompt.md", prompt)
    ready = tmp_path / "ready"
    release = tmp_path / "release"
    monkeypatch.setenv("LUNA_READY_BARRIER", str(ready))
    monkeypatch.setenv("LUNA_READY_RELEASE", str(release))

    started = luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    _wait_until(ready.exists, "fake Luna readiness")
    assert started["state"] in {"starting", "running"}
    assert luna_worker.status(cwd=workspace)["state"] == "running"
    release.write_text("release", encoding="utf-8")
    assert _wait_terminal(workspace)["state"] == "succeeded"

    record = _record(trace)
    assert record["argv"][:12] == [
        str(fake.resolve()),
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
        str(workspace.resolve()),
    ]
    for setting in (
        'model_reasoning_effort="max"',
        'approval_policy="never"',
        "features.multi_agent=false",
        "features.memories=false",
        "mcp_servers={}",
        'web_search="disabled"',
    ):
        assert setting in record["argv"]
    assert record["argv"][-1] == "-"
    assert record["cwd"] == str(workspace.resolve())
    assert record["prompt"] == base64.b64encode(prompt).decode("ascii")
    assert record["prompt_marker_in_env"] is False
    assert record["codex_thread_id"] is None
    assert record["codex_cli_path"] is None
    assert "CODEX_MULTIPROVIDER_HOME" not in record["env_keys"]
    assert "PYTHONPATH" not in record["env_keys"]
    assert record["home_mode"] == 0o700
    assert record["entries"] == ["auth.json"]
    assert record["auth_is_symlink"] is True
    assert record["auth_target"] == str(auth_file.resolve())
    assert not Path(str(record["home"])).exists()

    job_dir = _job_dir(workspace)
    assert stat.S_IMODE(job_dir.stat().st_mode) == 0o700
    for path in job_dir.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
        if path.is_file():
            assert b"prompt-only-marker" not in path.read_bytes()


def test_initiating_process_group_death_does_not_end_the_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    child_ready = tmp_path / "child-ready"
    child_release = tmp_path / "child-release"
    wrapper_ready = tmp_path / "wrapper-ready"
    monkeypatch.setenv("LUNA_READY_BARRIER", str(child_ready))
    monkeypatch.setenv("LUNA_READY_RELEASE", str(child_release))
    environment = os.environ.copy()
    wrapper = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import pathlib,signal; "
                "from codex_multiprovider.luna_worker import start; "
                f"start(cwd=pathlib.Path({str(workspace)!r}), "
                f"prompt_file=pathlib.Path({str(prompt_file)!r})); "
                f"pathlib.Path({str(wrapper_ready)!r}).write_text('ready'); "
                "signal.pause()"
            ),
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        start_new_session=True,
    )
    try:
        _wait_until(wrapper_ready.exists, "initiating wrapper readiness")
        _wait_until(child_ready.exists, "detached child readiness")
        os.killpg(wrapper.pid, signal.SIGKILL)
        wrapper.wait(timeout=5.0)
        assert luna_worker.status(cwd=workspace)["state"] == "running"
        child_release.write_text("release", encoding="utf-8")
        assert _wait_terminal(workspace)["state"] == "succeeded"
    finally:
        if wrapper.poll() is None:
            os.killpg(wrapper.pid, signal.SIGKILL)
            wrapper.wait(timeout=5.0)
        state = luna_worker.status(cwd=workspace)["state"]
        if state not in luna_worker._TERMINAL_STATES:
            luna_worker.cancel(cwd=workspace)


@pytest.mark.parametrize(
    ("action", "terminal_state"), [("cancel", "cancelled"), ("signal", "interrupted")]
)
def test_starting_supervisor_handles_cancel_and_external_signal_without_spawning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    terminal_state: str,
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    resolved = workspace.resolve()
    key = luna_worker._worktree_key(resolved)
    job_id = "b" * 32
    job_dir = luna_worker._job_directory(key)
    lock = luna_worker._open_job_lock(job_dir, required=True)
    assert lock is not None
    luna_worker._write_status(job_dir, luna_worker._initial_status(key, job_id))
    prompt_read, prompt_write = os.pipe()
    ack_read, ack_write = os.pipe()
    os.write(prompt_write, b"bounded prompt")
    os.close(prompt_write)
    paused = tmp_path / f"{action}-paused"

    def paused_run_child(**arguments: object) -> luna_supervisor._RunResult:
        paused.write_text("paused", encoding="utf-8")
        signal_state = arguments["signal_state"]
        assert isinstance(signal_state, luna_supervisor._SignalState)
        while True:
            if action == "cancel" and luna_worker._cancel_requested(job_dir, job_id):
                return luna_supervisor._RunResult(130, None, True)
            if action == "signal" and signal_state.signal_number is not None:
                return luna_supervisor._RunResult(
                    luna_supervisor._shell_returncode(-signal_state.signal_number),
                    signal_state.signal_number,
                )
            time.sleep(0.01)

    monkeypatch.setattr(luna_supervisor, "_run_child", paused_run_child)
    child = os.fork()
    if child == 0:
        code = luna_supervisor._supervise(
            key=key,
            cwd=resolved,
            prompt_fd=prompt_read,
            ack_fd=ack_write,
            lock_fd=lock.fileno(),
        )
        os._exit(code)

    os.close(prompt_read)
    os.close(ack_write)
    lock.close()
    reaped = False
    try:
        _wait_until(paused.exists, f"{action} startup pause")
        private = luna_worker._read_status(job_dir)
        assert private["state"] == "starting"
        if action == "cancel":
            assert luna_worker.cancel(cwd=workspace)["state"] == "cancel_requested"
        else:
            os.kill(int(private["supervisor_pid"]), signal.SIGTERM)

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            waited, wait_status = os.waitpid(child, os.WNOHANG)
            if waited == child:
                reaped = True
                assert os.waitstatus_to_exitcode(wait_status) == 0
                break
            time.sleep(0.01)
        assert reaped, "paused supervisor did not exit"
        assert luna_worker.status(cwd=workspace)["state"] == terminal_state
        assert not trace.exists()
        acquired = luna_worker._open_job_lock(job_dir, required=False)
        assert acquired is not None
        acquired.close()

        prompt_file = _private_prompt(tmp_path / f"{action}-restart.md")
        luna_worker.start(cwd=workspace, prompt_file=prompt_file)
        assert _wait_terminal(workspace)["state"] == "succeeded"
    finally:
        os.close(ack_read)
        if not reaped:
            with suppress(ProcessLookupError):
                os.kill(child, signal.SIGKILL)
            os.waitpid(child, 0)


def test_uncommitted_group_witness_exits_when_its_owner_disappears() -> None:
    commit_read, commit_write = os.pipe()
    witness = subprocess.Popen(
        luna_supervisor._witness_command(commit_read),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        process_group=0,
        close_fds=True,
        pass_fds=(commit_read,),
    )
    os.close(commit_read)
    try:
        witness_birth = luna_worker._process_birth(witness.pid)
        assert witness_birth is not None
        assert luna_worker._same_process(
            witness.pid, witness_birth, require_group_leader=True
        )
        os.close(commit_write)
        commit_write = -1
        assert witness.wait(timeout=5.0) == 0
        assert not _pid_exists(witness.pid)
    finally:
        if commit_write >= 0:
            os.close(commit_write)
        if witness.poll() is None:
            witness.kill()
            witness.wait()


def test_worker_spawn_failure_reaps_committed_witness_and_allows_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    resolved = workspace.resolve()
    key = luna_worker._worktree_key(resolved)
    job_id = "f" * 32
    job_dir = luna_worker._job_directory(key)
    lock = luna_worker._open_job_lock(job_dir, required=True)
    assert lock is not None
    luna_worker._write_status(job_dir, luna_worker._initial_status(key, job_id))
    prompt_read, prompt_write = os.pipe()
    ack_read, ack_write = os.pipe()
    os.write(prompt_write, b"bounded prompt")
    os.close(prompt_write)
    witness_record = tmp_path / "committed-witness-pid"
    child = os.fork()
    if child == 0:
        os.close(ack_read)
        original_popen = luna_supervisor.subprocess.Popen
        calls = 0

        def fail_worker_spawn(*args: object, **kwargs: object) -> object:
            nonlocal calls
            calls += 1
            if calls == 1:
                witness = original_popen(*args, **kwargs)
                witness_record.write_text(str(witness.pid), encoding="utf-8")
                return witness
            raise OSError("synthetic post-commit worker spawn failure")

        luna_supervisor.subprocess.Popen = fail_worker_spawn  # type: ignore[assignment]
        code = luna_supervisor._supervise(
            key=key,
            cwd=resolved,
            prompt_fd=prompt_read,
            ack_fd=ack_write,
            lock_fd=lock.fileno(),
        )
        os._exit(code)

    os.close(prompt_read)
    os.close(ack_write)
    lock.close()
    reaped = False
    try:
        waited, wait_status = os.waitpid(child, 0)
        reaped = True
        assert waited == child
        assert os.waitstatus_to_exitcode(wait_status) == 2
        final = luna_worker.status(cwd=workspace)
        assert final["state"] == "failed"
        assert final["reason"] == "supervisor_error"
        witness_pid = int(witness_record.read_text(encoding="utf-8"))
        _wait_until(lambda: not _pid_exists(witness_pid), "committed witness cleanup")
        assert not list(job_dir.glob("home-*"))
        available = luna_worker._open_job_lock(job_dir, required=False)
        assert available is not None
        available.close()

        prompt_file = _private_prompt(tmp_path / "restart-prompt.md")
        luna_worker.start(cwd=workspace, prompt_file=prompt_file)
        assert _wait_terminal(workspace)["state"] == "succeeded"
    finally:
        os.close(ack_read)
        if not reaped:
            with suppress(ProcessLookupError):
                os.kill(child, signal.SIGKILL)
            os.waitpid(child, 0)


def test_concurrent_starts_admit_exactly_one_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    ready = tmp_path / "ready"
    release = tmp_path / "release"
    monkeypatch.setenv("LUNA_READY_BARRIER", str(ready))
    monkeypatch.setenv("LUNA_READY_RELEASE", str(release))

    def launch() -> object:
        try:
            return luna_worker.start(cwd=workspace, prompt_file=prompt_file)
        except ValueError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: launch(), range(2)))
    assert sum(isinstance(result, dict) for result in results) == 1
    errors = [result for result in results if isinstance(result, ValueError)]
    assert len(errors) == 1
    assert "already owns" in str(errors[0])
    _wait_until(ready.exists, "winning worker readiness")
    release.write_text("release", encoding="utf-8")
    assert _wait_terminal(workspace)["state"] == "succeeded"


def test_status_rereads_terminal_state_while_holding_the_reconciliation_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    ready = tmp_path / "ready"
    release = tmp_path / "release"
    monkeypatch.setenv("LUNA_READY_BARRIER", str(ready))
    monkeypatch.setenv("LUNA_READY_RELEASE", str(release))
    luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    _wait_until(ready.exists, "worker readiness")
    original = luna_worker._open_job_lock

    def acquire_after_terminal(job_dir: Path, *, required: bool) -> object:
        assert required is False
        release.write_text("release", encoding="utf-8")
        _wait_until(
            lambda: luna_worker._read_status(job_dir)["state"] == "succeeded",
            "private terminal status",
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            acquired = original(job_dir, required=False)
            if acquired is not None:
                return acquired
            time.sleep(0.01)
        pytest.fail("terminal owner lock was not released")

    monkeypatch.setattr(luna_worker, "_open_job_lock", acquire_after_terminal)
    final = luna_worker.status(cwd=workspace)
    assert final["state"] == "succeeded"
    assert luna_worker._read_status(_job_dir(workspace))["state"] == "succeeded"


def test_status_retries_the_lock_before_writing_orphaned_from_a_stale_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    ready = tmp_path / "ready"
    release = tmp_path / "release"
    monkeypatch.setenv("LUNA_READY_BARRIER", str(ready))
    monkeypatch.setenv("LUNA_READY_RELEASE", str(release))
    luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    _wait_until(ready.exists, "worker readiness")
    job_dir = _job_dir(workspace)
    original_lock = luna_worker._open_job_lock
    attempts = 0

    def fail_first_lock(path: Path, *, required: bool) -> object:
        nonlocal attempts
        assert required is False
        attempts += 1
        if attempts == 1:
            return None
        return original_lock(path, required=False)

    def finish_before_identity_result(*_args: object, **_kwargs: object) -> bool:
        release.write_text("release", encoding="utf-8")
        _wait_until(
            lambda: luna_worker._read_status(job_dir)["state"] == "succeeded",
            "private terminal status",
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            probe = original_lock(job_dir, required=False)
            if probe is not None:
                probe.close()
                break
            time.sleep(0.01)
        else:
            pytest.fail("terminal owner lock was not released")
        return False

    monkeypatch.setattr(luna_worker, "_open_job_lock", fail_first_lock)
    monkeypatch.setattr(luna_worker, "_same_process", finish_before_identity_result)
    final = luna_worker.status(cwd=workspace)
    assert attempts == 2
    assert final["state"] == "succeeded"
    assert luna_worker._read_status(job_dir)["state"] == "succeeded"


def test_cancel_refuses_to_cross_into_a_replacement_job_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    resolved = workspace.resolve()
    key = luna_worker._worktree_key(resolved)
    job_dir = luna_worker._job_directory(key)
    lock = luna_worker._open_job_lock(job_dir, required=True)
    assert lock is not None
    processes = [
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        for _ in range(2)
    ]
    try:
        births = [luna_worker._process_birth(process.pid) for process in processes]
        assert all(births)
        first = luna_worker._initial_status(key, "c" * 32)
        first.update(
            {
                "state": "running",
                "supervisor_pid": processes[0].pid,
                "supervisor_birth": births[0],
            }
        )
        luna_worker._write_status(job_dir, first)
        original_atomic_json = luna_worker.atomic_json

        def replace_generation(path: Path, value: object) -> None:
            original_atomic_json(path, value)
            if path == luna_worker._cancel_path(job_dir):
                replacement = luna_worker._initial_status(key, "d" * 32)
                replacement.update(
                    {
                        "state": "running",
                        "supervisor_pid": processes[1].pid,
                        "supervisor_birth": births[1],
                    }
                )
                luna_worker._write_status(job_dir, replacement)

        monkeypatch.setattr(luna_worker, "atomic_json", replace_generation)
        with pytest.raises(ValueError, match="changed before cancellation"):
            luna_worker.cancel(cwd=workspace)
        assert processes[1].poll() is None
        assert luna_worker._read_status(job_dir)["job_id"] == "d" * 32
    finally:
        lock.close()
        for process in processes:
            if process.poll() is None:
                process.kill()
            process.wait()


def test_failed_detached_spawn_closes_every_transport_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    original_pipe = os.pipe
    descriptors: list[int] = []

    def tracked_pipe() -> tuple[int, int]:
        pair = original_pipe()
        descriptors.extend(pair)
        return pair

    def fail_spawn(*_args: object, **_kwargs: object) -> None:
        raise OSError("synthetic detached spawn failure")

    monkeypatch.setattr(luna_worker.os, "pipe", tracked_pipe)
    monkeypatch.setattr(luna_worker.subprocess, "Popen", fail_spawn)
    with pytest.raises(OSError, match="synthetic detached spawn failure"):
        luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    assert len(descriptors) == 4
    for descriptor in descriptors:
        with pytest.raises(OSError):
            os.fstat(descriptor)


def test_cancel_kills_worker_group_and_cleans_private_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    ready = tmp_path / "ready"
    release = tmp_path / "release"
    grandchild_ready = tmp_path / "grandchild-ready"
    term_marker = tmp_path / "primary-term"
    monkeypatch.setenv("LUNA_READY_BARRIER", str(ready))
    monkeypatch.setenv("LUNA_READY_RELEASE", str(release))
    monkeypatch.setenv("LUNA_GRANDCHILD_READY", str(grandchild_ready))
    monkeypatch.setenv("LUNA_TERM_MARKER", str(term_marker))
    luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    _wait_until(ready.exists, "worker readiness")
    record = _record(trace)
    child_pid = int(record["pid"])
    grandchild_pid = int(record["grandchild_pid"])
    home = Path(str(record["home"]))

    requested = luna_worker.cancel(cwd=workspace)
    assert requested["state"] in {"cancel_requested", "cancelled"}
    final = _wait_terminal(workspace)
    assert final["state"] == "cancelled"
    assert term_marker.read_text(encoding="utf-8") == "term"
    _wait_until(lambda: not _pid_exists(child_pid), "cancelled worker")
    _wait_until(lambda: not _pid_exists(grandchild_pid), "cancelled descendant")
    assert not home.exists()


def test_fast_primary_exit_before_grace_signal_still_releases_group_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    job_dir = luna_worker._job_directory(
        luna_worker._worktree_key(workspace.resolve())
    )
    lock = luna_worker._open_job_lock(job_dir, required=True)
    assert lock is not None
    witness = subprocess.Popen(
        [sys.executable, "-c", "import signal; signal.pause()"],
        process_group=0,
        close_fds=True,
        pass_fds=(lock.fileno(),),
    )
    release = tmp_path / "fast-primary-release"
    environment = os.environ.copy()
    environment["FAST_PRIMARY_RELEASE"] = str(release)
    worker = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import os,pathlib,time\n"
                "p=pathlib.Path(os.environ['FAST_PRIMARY_RELEASE'])\n"
                "while not p.exists(): time.sleep(0.01)\n"
            ),
        ],
        env=environment,
        process_group=witness.pid,
        close_fds=True,
        pass_fds=(lock.fileno(),),
    )
    lock.close()
    try:
        witness_birth = luna_worker._process_birth(witness.pid)
        worker_birth = luna_worker._process_birth(worker.pid)
        assert witness_birth is not None
        assert worker_birth is not None
        release.write_text("release", encoding="utf-8")
        assert worker.wait(timeout=5.0) == 0

        with ThreadPoolExecutor(max_workers=1) as pool:
            reaped = pool.submit(witness.wait)
            luna_supervisor._terminate_process_group(
                witness.pid,
                signal.SIGTERM,
                witness_birth,
                worker_birth,
                worker,
            )
            assert reaped.result(timeout=5.0) == -signal.SIGKILL
        available = luna_worker._wait_for_job_lock(
            job_dir, luna_worker._INTERRUPT_GRACE_SECONDS
        )
        assert available is not None
        available.close()
    finally:
        for process in (worker, witness):
            if process.poll() is None:
                process.kill()
            process.wait()


def test_supervisor_sigkill_is_truthfully_orphaned_and_recoverable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    ready = tmp_path / "ready"
    release = tmp_path / "release"
    grandchild_ready = tmp_path / "grandchild-ready"
    monkeypatch.setenv("LUNA_READY_BARRIER", str(ready))
    monkeypatch.setenv("LUNA_READY_RELEASE", str(release))
    monkeypatch.setenv("LUNA_GRANDCHILD_READY", str(grandchild_ready))
    luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    _wait_until(ready.exists, "worker readiness")
    private_status = luna_worker._read_status(_job_dir(workspace))
    supervisor_pid = int(private_status["supervisor_pid"])
    record = _record(trace)
    child_pid = int(record["pid"])
    grandchild_pid = int(record["grandchild_pid"])
    home = Path(str(record["home"]))

    os.kill(supervisor_pid, signal.SIGKILL)
    _wait_until(
        lambda: luna_worker.status(cwd=workspace)["state"] == "orphaned",
        "truthful orphan status",
    )
    with pytest.raises(ValueError, match="already owns"):
        luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    final = luna_worker.cancel(cwd=workspace)
    assert final["state"] == "cancelled"
    _wait_until(lambda: not _pid_exists(child_pid), "orphaned worker cleanup")
    _wait_until(lambda: not _pid_exists(grandchild_pid), "orphaned descendant cleanup")
    assert not home.exists()


def test_orphan_cancel_uses_persisted_group_leader_after_worker_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    resolved = workspace.resolve()
    key = luna_worker._worktree_key(resolved)
    job_dir = luna_worker._job_directory(key)
    lock = luna_worker._open_job_lock(job_dir, required=True)
    assert lock is not None
    trace = tmp_path / "orphan-group.json"
    worker_release = tmp_path / "worker-release"
    script = (
        "import json,os,pathlib,signal,time\n"
        "trace=pathlib.Path(os.environ['TRACE'])\n"
        "release=pathlib.Path(os.environ['WORKER_RELEASE'])\n"
        "signal.signal(signal.SIGCHLD, signal.SIG_IGN)\n"
        "worker=os.fork()\n"
        "if worker == 0:\n"
        "    while not release.exists(): time.sleep(0.01)\n"
        "    os._exit(0)\n"
        "stubborn=os.fork()\n"
        "if stubborn == 0:\n"
        "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "    while True: signal.pause()\n"
        "trace.write_text(json.dumps({'worker': worker, 'stubborn': stubborn}))\n"
        "while True: signal.pause()\n"
    )
    environment = os.environ.copy()
    environment.update(TRACE=str(trace), WORKER_RELEASE=str(worker_release))
    witness = subprocess.Popen(
        [sys.executable, "-c", script],
        env=environment,
        start_new_session=True,
        close_fds=True,
        pass_fds=(lock.fileno(),),
    )
    worker_pid: int | None = None
    stubborn_pid: int | None = None
    lock_closed = False
    try:
        witness_birth = luna_worker._process_birth(witness.pid)
        assert witness_birth is not None
        _wait_until(trace.exists, "orphan process-group identities")
        identities = json.loads(trace.read_text(encoding="utf-8"))
        worker_pid = int(identities["worker"])
        stubborn_pid = int(identities["stubborn"])
        worker_birth = luna_worker._process_birth(worker_pid)
        assert worker_birth is not None
        value = luna_worker._initial_status(key, "e" * 32)
        value.update(
            state="orphaned",
            reason="supervisor_lost",
            supervisor_pid=999_999,
            supervisor_birth="lost",
            worker_pid=worker_pid,
            worker_birth=worker_birth,
            group_witness_pid=witness.pid,
            group_witness_birth=witness_birth,
        )
        luna_worker._write_status(job_dir, value)
        lock.close()
        lock_closed = True
        worker_release.write_text("release", encoding="utf-8")
        _wait_until(lambda: not _pid_exists(worker_pid), "orphaned worker exit")

        with ThreadPoolExecutor(max_workers=1) as pool:
            reaped = pool.submit(witness.wait)
            final = luna_worker.cancel(cwd=workspace)
            assert reaped.result(timeout=5.0) == -signal.SIGKILL
        assert final["state"] == "cancelled"
        assert not _pid_exists(witness.pid)
        _wait_until(lambda: not _pid_exists(stubborn_pid), "persisted orphan descendant cleanup")
        available = luna_worker._open_job_lock(job_dir, required=False)
        assert available is not None
        available.close()
    finally:
        if not lock_closed:
            lock.close()
        if witness.poll() is None:
            witness.kill()
            witness.wait()
        for pid in (worker_pid, stubborn_pid):
            if pid is not None and _pid_exists(pid):
                with suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)


def test_free_lock_reconciles_nonterminal_status_and_cleans_stale_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    resolved = workspace.resolve()
    key = luna_worker._worktree_key(resolved)
    job_dir = luna_worker._job_directory(key)
    home = job_dir / "home-stale"
    home.mkdir(mode=0o700)
    (home / "auth.json").write_text("synthetic", encoding="utf-8")
    value = luna_worker._initial_status(key, "a" * 32)
    value.update(
        {
            "state": "running",
            "supervisor_pid": 999_999,
            "supervisor_birth": "never",
            "worker_pid": 999_998,
            "worker_birth": "never",
            "home_name": home.name,
        }
    )
    luna_worker._write_status(job_dir, value)

    reconciled = luna_worker.status(cwd=workspace)
    assert reconciled["state"] == "interrupted"
    assert reconciled["reason"] == "owner_lost"
    assert not home.exists()

    prompt_file = _private_prompt(tmp_path / "prompt.md")
    luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    assert _wait_terminal(workspace)["state"] == "succeeded"


@pytest.mark.parametrize(("exit_code", "state"), [(0, "succeeded"), (19, "failed")])
def test_terminal_status_preserves_child_exit_and_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exit_code: int,
    state: str,
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    monkeypatch.setenv("LUNA_EXIT", str(exit_code))

    luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    final = _wait_terminal(workspace)
    assert final["state"] == state
    assert final["exit_code"] == exit_code
    assert not Path(str(_record(trace)["home"])).exists()


def test_normal_exit_kills_unexpected_residual_descendant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    grandchild_ready = tmp_path / "grandchild-ready"
    monkeypatch.setenv("LUNA_GRANDCHILD_READY", str(grandchild_ready))

    luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    assert _wait_terminal(workspace)["state"] == "succeeded"
    record = _record(trace)
    grandchild_pid = int(record["grandchild_pid"])
    _wait_until(lambda: not _pid_exists(grandchild_pid), "residual descendant cleanup")


def test_group_signal_refuses_a_reused_witness_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signalled = False

    monkeypatch.setattr(luna_worker, "_same_process", lambda *_args, **_kwargs: False)

    def record_signal(*_args: object, **_kwargs: object) -> None:
        nonlocal signalled
        signalled = True

    monkeypatch.setattr(luna_worker.os, "killpg", record_signal)
    with pytest.raises(ValueError, match="identity changed"):
        luna_worker._signal_verified_process_group(
            456, "reused-witness-birth", signal.SIGKILL
        )
    assert signalled is False


def test_replaced_auth_link_fails_closed_and_cleans_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")
    monkeypatch.setenv("LUNA_REPLACE_AUTH", "1")

    luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    final = _wait_terminal(workspace)
    assert final["state"] == "failed"
    assert final["reason"] == "supervisor_error"
    assert not Path(str(_record(trace)["home"])).exists()


@pytest.mark.parametrize("kind", ["public", "inside", "empty", "missing"])
def test_invalid_prompt_fails_before_job_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = tmp_path / "prompt.md"
    if kind == "public":
        prompt_file.write_bytes(b"unsafe")
        prompt_file.chmod(0o644)
    elif kind == "inside":
        prompt_file = _private_prompt(workspace / "prompt.md", b"inside")
    elif kind == "empty":
        prompt_file = _private_prompt(prompt_file, b"")
    else:
        prompt_file = tmp_path / "missing.md"

    with pytest.raises(ValueError, match=r"prompt|outside|chmod"):
        luna_worker.start(cwd=workspace, prompt_file=prompt_file)
    assert not trace.exists()


def test_status_requires_an_existing_job_and_start_requires_prompt_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="no Luna job"):
        luna_worker.status(cwd=workspace)
    with pytest.raises(ValueError, match="requires --prompt-file"):
        luna_worker.start(cwd=workspace, prompt_file=None)


def test_new_parser_rejects_the_removed_foreground_contract(tmp_path: Path) -> None:
    parsed = parser().parse_args(
        [
            "worker",
            "luna",
            "start",
            "--cwd",
            str(tmp_path),
            "--prompt-file",
            str(tmp_path / "prompt.md"),
        ]
    )
    assert parsed.luna_command == "start"
    with pytest.raises(SystemExit) as old:
        parser().parse_args(["worker", "luna", "--cwd", str(tmp_path)])
    assert old.value.code == 2
    with pytest.raises(SystemExit) as unknown:
        parser().parse_args(
            ["worker", "luna", "start", "--cwd", str(tmp_path), "--model", "other"]
        )
    assert unknown.value.code == 2
