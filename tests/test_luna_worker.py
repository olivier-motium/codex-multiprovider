from __future__ import annotations

import base64
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from codex_multiprovider import luna_worker
from codex_multiprovider.cli import parser
from codex_multiprovider.config import Config
from codex_multiprovider.security import SecurityError


class _BinaryStdin:
    def __init__(self, value: bytes) -> None:
        self.buffer = io.BytesIO(value)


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
        "snapshot = {\n"
        "    'argv': sys.argv,\n"
        "    'env_keys': sorted(os.environ),\n"
        "    'codex_home_env': os.environ.get('CODEX_HOME'),\n"
        "    'codex_thread_id': os.environ.get('CODEX_THREAD_ID'),\n"
        "    'codex_cli_path': os.environ.get('CODEX_CLI_PATH'),\n"
        "    'parent_sentinel': os.environ.get('LUNA_PARENT_SENTINEL'),\n"
        "    'prompt_marker_in_env': any(\n"
        "        'prompt-only-marker' in value for value in os.environ.values()\n"
        "    ),\n"
        "    'cwd': os.getcwd(),\n"
        "    'home': str(home),\n"
        "    'home_mode': stat.S_IMODE(home.stat().st_mode),\n"
        "    'entries_before_trace': sorted(item.name for item in home.iterdir()),\n"
        "    'auth_is_symlink': auth.is_symlink(),\n"
        "    'auth_target': os.readlink(auth) if auth.is_symlink() else None,\n"
        "    'auth_resolved': str(auth.resolve()) if auth.exists() else None,\n"
        "    'agents_exists': (home / 'AGENTS.md').exists(),\n"
        "    'config_exists': (home / 'config.toml').exists(),\n"
        "    'skills_exists': (home / 'skills').exists(),\n"
        "    'prompt': base64.b64encode(prompt).decode('ascii'),\n"
        "}\n"
        "pathlib.Path(os.environ['LUNA_TRACE']).write_text(\n"
        "    json.dumps(snapshot, sort_keys=True), encoding='utf-8'\n"
        ")\n"
        "grandchild = None\n"
        "grandchild_ready = os.environ.get('LUNA_GRANDCHILD_READY')\n"
        "if grandchild_ready:\n"
        "    grandchild = subprocess.Popen(\n"
        "        [sys.executable, os.environ['LUNA_STUBBORN_CHILD'], grandchild_ready]\n"
        "    )\n"
        "    while not pathlib.Path(grandchild_ready).exists():\n"
        "        time.sleep(0.01)\n"
        "ready_trace = os.environ.get('LUNA_READY_TRACE')\n"
        "ready_barrier = os.environ.get('LUNA_READY_BARRIER')\n"
        "if ready_trace and ready_barrier:\n"
        "    pathlib.Path(ready_trace).write_text(\n"
        "        json.dumps({\n"
        "            'pid': os.getpid(),\n"
        "            'home': str(home),\n"
        "            'grandchild_pid': grandchild.pid if grandchild else None,\n"
        "        }), encoding='utf-8'\n"
        "    )\n"
        "    pathlib.Path(ready_barrier).write_text('ready', encoding='utf-8')\n"
        "    ready_release = os.environ.get('LUNA_READY_RELEASE')\n"
        "    while ready_release and not pathlib.Path(ready_release).exists():\n"
        "        time.sleep(0.01)\n"
        "stdout = os.environ.get('LUNA_STDOUT')\n"
        "if stdout is not None:\n"
        "    sys.stdout.buffer.write(stdout.encode('utf-8'))\n"
        "    sys.stdout.buffer.flush()\n"
        "stderr = os.environ.get('LUNA_STDERR')\n"
        "if stderr is not None:\n"
        "    sys.stderr.buffer.write(stderr.encode('utf-8'))\n"
        "    sys.stderr.buffer.flush()\n"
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
    source_home.chmod(0o700)
    auth_file = source_home / "auth.json"
    auth_file.write_bytes(b'{"synthetic":true}\n')
    auth_file.chmod(0o600)
    (source_home / "AGENTS.md").write_text("resident orientation", encoding="utf-8")
    (source_home / "config.toml").write_text("resident = true\n", encoding="utf-8")
    (source_home / "skills").mkdir(mode=0o700)
    (source_home / "skills" / "resident.md").write_text("resident skill", encoding="utf-8")

    trace = tmp_path / "trace.json"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(source_home))
    monkeypatch.setenv("CODEX_THREAD_ID", "must-not-pass")
    monkeypatch.setenv("CODEX_CLI_PATH", "must-not-pass")
    monkeypatch.setenv("LUNA_TRACE", str(trace))
    monkeypatch.setenv("LUNA_STUBBORN_CHILD", str(tmp_path / "stubborn-child.py"))
    monkeypatch.setattr(sys, "stdin", _BinaryStdin(b"synthetic stdin prompt"))
    return fake, workspace, source_home, auth_file, trace


def _record(trace: Path) -> dict[str, object]:
    return json.loads(trace.read_text(encoding="utf-8"))


def _private_prompt(path: Path, content: bytes = b"valid prompt") -> Path:
    path.write_bytes(content)
    path.chmod(0o600)
    return path


def _wait_until(predicate: object, description: str) -> None:
    assert callable(predicate)
    deadline = time.monotonic() + 5.0
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail(f"timed out waiting for {description}")
        time.sleep(0.01)


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def test_exact_command_isolated_environment_and_auth_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, workspace, source_home, auth_file, trace = _prepare(tmp_path, monkeypatch)
    prompt = b"outcome prompt-only-marker\x00with bytes"
    prompt_file = _private_prompt(tmp_path / "prompt.md", prompt)
    monkeypatch.setenv("LUNA_PARENT_SENTINEL", "retained-environment-value")
    parent_environment = os.environ.copy()

    assert luna_worker.run(cwd=workspace, prompt_file=prompt_file) == 0

    record = _record(trace)
    expected_argv = [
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
        "-c",
        'model_reasoning_effort="max"',
        "-c",
        'approval_policy="never"',
        "-c",
        'cli_auth_credentials_store="file"',
        "-c",
        luna_worker.LUNA_DEVELOPER_INSTRUCTIONS,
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
    assert record["argv"] == expected_argv
    assert record["cwd"] == str(workspace.resolve())
    assert record["prompt"] == base64.b64encode(prompt).decode("ascii")

    expected_environment_keys = set(parent_environment)
    expected_environment_keys.discard("CODEX_THREAD_ID")
    expected_environment_keys.discard("CODEX_CLI_PATH")
    expected_environment_keys.add("CODEX_HOME")
    assert record["env_keys"] == sorted(expected_environment_keys)
    assert record["codex_home_env"] == record["home"]
    assert record["codex_thread_id"] is None
    assert record["codex_cli_path"] is None
    assert record["parent_sentinel"] == "retained-environment-value"
    assert record["prompt_marker_in_env"] is False
    assert all("prompt-only-marker" not in value for value in record["argv"])

    assert record["home_mode"] == 0o700
    assert record["entries_before_trace"] == ["auth.json"]
    assert record["auth_is_symlink"] is True
    assert record["auth_target"] == str(auth_file.resolve())
    assert record["auth_resolved"] == str(auth_file.resolve())
    assert record["agents_exists"] is False
    assert record["config_exists"] is False
    assert record["skills_exists"] is False
    assert Path(record["home"]).is_absolute()
    assert not Path(record["home"]).exists()
    assert source_home.exists()


def test_stdin_prompt_is_sent_as_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt = b"stdin-only-prompt-marker\xff"
    monkeypatch.setattr(sys, "stdin", _BinaryStdin(prompt))

    assert luna_worker.run(cwd=workspace, prompt_file=None) == 0

    assert _record(trace)["prompt"] == base64.b64encode(prompt).decode("ascii")


def test_default_codex_home_is_used_when_environment_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    default_home = tmp_path / "default-user-home"
    default_codex_home = default_home / ".codex"
    default_codex_home.mkdir(mode=0o700, parents=True)
    default_auth = default_codex_home / "auth.json"
    default_auth.write_bytes(b"default synthetic auth")
    default_auth.chmod(0o600)
    monkeypatch.delenv("CODEX_HOME")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: default_home))

    assert luna_worker.run(cwd=workspace, prompt_file=None) == 0

    assert _record(trace)["auth_target"] == str(default_auth.resolve())


def test_configured_executable_wins_over_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configured, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    path_dir = tmp_path / "path"
    path_dir.mkdir()
    _fake_codex(path_dir, "codex")
    monkeypatch.setenv("PATH", str(path_dir))

    assert luna_worker.run(cwd=workspace, prompt_file=None) == 0

    assert _record(trace)["argv"][0] == str(configured.resolve())


@pytest.mark.parametrize(
    ("exit_code", "expected"),
    [(0, 0), (19, 19)],
)
def test_normal_and_nonzero_exit_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int, expected: int
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("LUNA_EXIT", str(exit_code))

    assert luna_worker.run(cwd=workspace, prompt_file=None) == expected

    assert not Path(_record(trace)["home"]).exists()


def test_liveness_emitter_is_fixed_safe_and_stops_after_wait_signal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class WaitSequence:
        def __init__(self) -> None:
            self.results = iter([False, True])
            self.timeouts: list[float] = []

        def wait(self, timeout: float) -> bool:
            self.timeouts.append(timeout)
            return next(self.results)

    stop_event = WaitSequence()
    stderr = io.StringIO()
    monkeypatch.setattr(luna_worker.sys, "stderr", stderr)

    luna_worker._emit_liveness(stop_event)  # type: ignore[arg-type]

    assert stop_event.timeouts == [luna_worker._LIVENESS_INTERVAL_SECONDS] * 2
    assert stderr.getvalue() == (
        "codex-multiprovider: Luna worker active; no completion claimed.\n"
    )
    assert "prompt-only-marker" not in stderr.getvalue()
    assert "/private/worker" not in stderr.getvalue()


@pytest.mark.parametrize(
    ("operation", "error"),
    [("write", BrokenPipeError("closed")), ("flush", ValueError("closed"))],
)
def test_liveness_emitter_ignores_stderr_failure(
    monkeypatch: pytest.MonkeyPatch, operation: str, error: Exception
) -> None:
    class WaitOnce:
        def wait(self, timeout: float) -> bool:
            return False

    class FailingStderr:
        def write(self, line: str) -> int:
            if operation == "write":
                raise error
            return len(line)

        def flush(self) -> None:
            if operation == "flush":
                raise error
            raise AssertionError("flush should not run after write failure")

    monkeypatch.setattr(luna_worker.sys, "stderr", FailingStderr())

    luna_worker._emit_liveness(WaitOnce())  # type: ignore[arg-type]


def test_signal_exit_is_shell_normalized_and_capped() -> None:
    assert luna_worker._shell_returncode(-signal.SIGTERM) == 128 + signal.SIGTERM
    assert luna_worker._shell_returncode(-200) == 255


def test_signal_exit_cleans_temporary_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("LUNA_SIGNAL", str(int(signal.SIGTERM)))

    assert luna_worker.run(cwd=workspace, prompt_file=None) == 128 + signal.SIGTERM

    assert not Path(_record(trace)["home"]).exists()


@pytest.mark.parametrize(
    ("interrupt", "expected"),
    [(signal.SIGTERM, 143), (signal.SIGINT, 130)],
)
@pytest.mark.parametrize("signal_scope", ["launcher", "process_group"])
def test_parent_interrupt_kills_child_and_cleans_temporary_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupt: signal.Signals,
    expected: int,
    signal_scope: str,
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "parent-interrupt-prompt.md")
    readiness_trace = tmp_path / "readiness.json"
    readiness_barrier = tmp_path / "readiness.barrier"
    readiness_release = tmp_path / "readiness.release"
    grandchild_ready = tmp_path / "grandchild.ready"
    monkeypatch.setenv("LUNA_READY_TRACE", str(readiness_trace))
    monkeypatch.setenv("LUNA_READY_BARRIER", str(readiness_barrier))
    monkeypatch.setenv("LUNA_READY_RELEASE", str(readiness_release))
    monkeypatch.setenv("LUNA_GRANDCHILD_READY", str(grandchild_ready))
    environment = os.environ.copy()
    launcher = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "codex_multiprovider",
            "worker",
            "luna",
            "--cwd",
            str(workspace),
            "--prompt-file",
            str(prompt_file),
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        start_new_session=True,
    )
    child_pid: int | None = None
    grandchild_pid: int | None = None
    try:
        _wait_until(readiness_barrier.exists, "the fake child's readiness barrier")
        readiness = json.loads(readiness_trace.read_text(encoding="utf-8"))
        child_pid = int(readiness["pid"])
        grandchild_pid = int(readiness["grandchild_pid"])
        temporary_home = Path(readiness["home"])
        assert _pid_exists(child_pid)
        assert _pid_exists(grandchild_pid)

        if signal_scope == "launcher":
            launcher.send_signal(interrupt)
        else:
            os.killpg(launcher.pid, interrupt)
        _wait_until(lambda: launcher.poll() is not None, "the interrupted launcher")
        assert launcher.returncode == expected
        _wait_until(lambda: not _pid_exists(child_pid), "the interrupted child")
        _wait_until(lambda: not _pid_exists(grandchild_pid), "the interrupted grandchild")
        _wait_until(
            lambda: not temporary_home.exists(), "the temporary Codex home cleanup"
        )
    finally:
        readiness_release.write_text("release", encoding="utf-8")
        if launcher.poll() is None:
            try:
                launcher.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                os.killpg(launcher.pid, signal.SIGKILL)
                launcher.wait(timeout=5.0)
        if child_pid is not None and _pid_exists(child_pid):
            os.kill(child_pid, signal.SIGKILL)
        if grandchild_pid is not None and _pid_exists(grandchild_pid):
            os.kill(grandchild_pid, signal.SIGKILL)


def test_signal_handlers_restore_after_ordinary_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)

    def sentinel(_signal_number: int, _frame: object) -> None:
        raise AssertionError("sentinel signal handler was invoked")

    previous_term = signal.signal(signal.SIGTERM, sentinel)
    previous_int = signal.signal(signal.SIGINT, sentinel)
    try:
        assert luna_worker.run(cwd=workspace, prompt_file=None) == 0
        restored = (
            signal.getsignal(signal.SIGTERM) is sentinel,
            signal.getsignal(signal.SIGINT) is sentinel,
        )
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        signal.signal(signal.SIGINT, previous_int)

    assert restored == (True, True)


def test_signal_during_finalization_maps_status_and_restores_handlers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)

    def sentinel(_signal_number: int, _frame: object) -> None:
        raise AssertionError("sentinel signal handler was invoked")

    original_join = threading.Thread.join

    def interrupt_join(thread: threading.Thread, timeout: float | None = None) -> None:
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        handler(signal.SIGTERM, None)
        original_join(thread, timeout)

    monkeypatch.setattr(threading.Thread, "join", interrupt_join)
    previous_term = signal.signal(signal.SIGTERM, sentinel)
    previous_int = signal.signal(signal.SIGINT, sentinel)
    try:
        assert luna_worker.run(cwd=workspace, prompt_file=None) == 143
        restored = (
            signal.getsignal(signal.SIGTERM) is sentinel,
            signal.getsignal(signal.SIGINT) is sentinel,
        )
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        signal.signal(signal.SIGINT, previous_int)

    assert restored == (True, True)


def test_parent_interrupt_handler_is_one_shot() -> None:
    handler = luna_worker._OneShotParentInterrupt()

    with pytest.raises(luna_worker._ParentInterrupt):
        handler(signal.SIGTERM, None)
    handler(signal.SIGINT, None)

    assert handler.signal_number == signal.SIGTERM


def test_normal_exit_kills_remaining_descendant_and_preserves_child_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    readiness_trace = tmp_path / "normal-readiness.json"
    readiness_barrier = tmp_path / "normal-readiness.barrier"
    grandchild_ready = tmp_path / "normal-grandchild.ready"
    monkeypatch.setenv("LUNA_READY_TRACE", str(readiness_trace))
    monkeypatch.setenv("LUNA_READY_BARRIER", str(readiness_barrier))
    monkeypatch.setenv("LUNA_GRANDCHILD_READY", str(grandchild_ready))
    child_pid: int | None = None
    grandchild_pid: int | None = None

    try:
        assert luna_worker.run(cwd=workspace, prompt_file=None) == 0
        readiness = json.loads(readiness_trace.read_text(encoding="utf-8"))
        child_pid = int(readiness["pid"])
        grandchild_pid = int(readiness["grandchild_pid"])
        temporary_home = Path(readiness["home"])
        _wait_until(lambda: not _pid_exists(child_pid), "the completed child")
        _wait_until(lambda: not _pid_exists(grandchild_pid), "the residual grandchild")
        assert not temporary_home.exists()
    finally:
        if child_pid is not None and _pid_exists(child_pid):
            os.kill(child_pid, signal.SIGKILL)
        if grandchild_pid is not None and _pid_exists(grandchild_pid):
            os.kill(grandchild_pid, signal.SIGKILL)


def test_spawn_error_cleans_temporary_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    call: dict[str, object] = {}

    def fail_to_spawn(*args: object, **kwargs: object) -> object:
        call.update(kwargs)
        environment = kwargs["env"]
        assert isinstance(environment, dict)
        temporary_home = Path(environment["CODEX_HOME"])
        call["entries"] = sorted(item.name for item in temporary_home.iterdir())
        call["auth_is_symlink"] = (temporary_home / "auth.json").is_symlink()
        raise OSError("synthetic spawn error")

    monkeypatch.setattr(luna_worker.subprocess, "Popen", fail_to_spawn)
    with pytest.raises(OSError, match="synthetic spawn error"):
        luna_worker.run(cwd=workspace, prompt_file=None)

    environment = call["env"]
    assert isinstance(environment, dict)
    temporary_home = Path(environment["CODEX_HOME"])
    assert call["entries"] == ["auth.json"]
    assert call["auth_is_symlink"] is True
    assert not temporary_home.exists()


def test_stdout_and_stderr_are_inherited_without_rewriting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    _, workspace, _, _, _ = _prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("LUNA_STDOUT", "stdout-fidelity\n")
    monkeypatch.setenv("LUNA_STDERR", "stderr-fidelity\n")

    assert luna_worker.run(cwd=workspace, prompt_file=None) == 0

    captured = capfd.readouterr()
    assert captured.out == "stdout-fidelity\n"
    assert captured.err == "stderr-fidelity\n"


def test_non_private_prompt_fails_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = tmp_path / "public-prompt.md"
    prompt_file.write_bytes(b"must not spawn")
    prompt_file.chmod(0o644)
    spawned = False

    def record_spawn(*args: object, **kwargs: object) -> object:
        nonlocal spawned
        spawned = True
        raise AssertionError("unsafe prompt spawned a child")

    monkeypatch.setattr(luna_worker.subprocess, "Popen", record_spawn)
    with pytest.raises(ValueError, match="chmod 600") as error:
        luna_worker.run(cwd=workspace, prompt_file=prompt_file)

    assert "must not spawn" not in str(error.value)
    assert not spawned
    assert not trace.exists()


def test_prompt_inside_worker_cwd_fails_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(workspace / "prompt.md", b"inside worktree")
    spawned = False

    def record_spawn(*args: object, **kwargs: object) -> object:
        nonlocal spawned
        spawned = True
        raise AssertionError("worktree prompt spawned a child")

    monkeypatch.setattr(luna_worker.subprocess, "Popen", record_spawn)
    with pytest.raises(ValueError, match="move it outside --cwd"):
        luna_worker.run(cwd=workspace, prompt_file=prompt_file)

    assert not spawned
    assert not trace.exists()


def test_prompt_symlink_resolving_inside_worker_cwd_fails_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    target = _private_prompt(workspace / "prompt-target.md", b"symlink target")
    prompt_file = tmp_path / "prompt-link.md"
    prompt_file.symlink_to(target)
    spawned = False

    def record_spawn(*args: object, **kwargs: object) -> object:
        nonlocal spawned
        spawned = True
        raise AssertionError("worktree-resolving prompt spawned a child")

    monkeypatch.setattr(luna_worker.subprocess, "Popen", record_spawn)
    with pytest.raises(ValueError, match="move it outside --cwd"):
        luna_worker.run(cwd=workspace, prompt_file=prompt_file)

    assert not spawned
    assert not trace.exists()


@pytest.mark.parametrize("prompt_kind", ["empty", "missing"])
def test_empty_or_missing_prompt_fails_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prompt_kind: str
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = tmp_path / "prompt.md"
    if prompt_kind == "empty":
        _private_prompt(prompt_file, b"")
    else:
        prompt_file = tmp_path / "missing-prompt.md"

    with pytest.raises(ValueError, match="prompt"):
        luna_worker.run(cwd=workspace, prompt_file=prompt_file)

    assert not trace.exists()


def test_empty_stdin_fails_before_spawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "stdin", _BinaryStdin(b""))

    with pytest.raises(ValueError, match="empty"):
        luna_worker.run(cwd=workspace, prompt_file=None)

    assert not trace.exists()


def test_bad_cwd_and_auth_fail_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, auth_file, trace = _prepare(tmp_path, monkeypatch)
    prompt_file = _private_prompt(tmp_path / "prompt.md")

    with pytest.raises(ValueError, match="cwd"):
        luna_worker.run(cwd=tmp_path / "missing-cwd", prompt_file=prompt_file)
    assert not trace.exists()

    auth_file.unlink()
    with pytest.raises(ValueError, match=r"auth\.json"):
        luna_worker.run(cwd=workspace, prompt_file=prompt_file)
    assert not trace.exists()


def test_unsafe_auth_fails_through_private_file_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, auth_file, trace = _prepare(tmp_path, monkeypatch)
    auth_file.chmod(0o640)

    with pytest.raises(SecurityError, match="another user"):
        luna_worker.run(cwd=workspace, prompt_file=None)

    assert not trace.exists()


def test_replaced_auth_link_fails_closed_and_cleans_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace, _, _, trace = _prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("LUNA_REPLACE_AUTH", "1")

    with pytest.raises(ValueError, match="symlink"):
        luna_worker.run(cwd=workspace, prompt_file=None)

    assert not Path(_record(trace)["home"]).exists()


def test_worker_parser_rejects_unknown_cli_flags(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as error:
        parser().parse_args(
            ["worker", "luna", "--cwd", str(tmp_path), "--model", "other-model"]
        )
    assert error.value.code == 2
