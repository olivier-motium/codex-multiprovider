from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest

from codex_multiprovider.providers import claude
from codex_multiprovider.providers.claude import (
    PROVIDER,
    BindingStore,
    ClaudeError,
    ClaudeRuntime,
    HistoryStore,
    normalize_start,
)
from codex_multiprovider.providers.claude_policy import permission_contract
from codex_multiprovider.providers.claude_route import ClaudeLaunch


class Capture:
    def __init__(self) -> None:
        self.values: list[dict[str, Any]] = []

    def send(self, value: dict[str, Any]) -> None:
        self.values.append(json.loads(json.dumps(value)))


class FakeWorker:
    instances: ClassVar[list[FakeWorker]] = []

    def __init__(
        self,
        executable: str,
        script: Path,
        configuration: dict[str, Any],
        on_event: Any,
    ) -> None:
        self.executable = executable
        self.script = script
        self.configuration = configuration
        self.on_event = on_event
        self.sent: list[dict[str, Any]] = []
        self.interrupted = False
        self.closed = False
        self.instances.append(self)

    def send(self, value: dict[str, Any]) -> None:
        self.sent.append(value)

    def interrupt(self) -> None:
        self.interrupted = True

    def close(self) -> None:
        self.closed = True


class FakeRoute:
    def __init__(self, launcher: Path, config_dir: Path) -> None:
        self.launcher = launcher
        self.config_dir = config_dir
        self.launches: list[tuple[str, str, int | None]] = []
        self.outcomes: list[str] = []

    def supports(self, model: str) -> bool:
        return model == "claude-opus-5"

    def launch(
        self, *, thread_id: str, model: str, expected_route_epoch: int | None = None
    ) -> ClaudeLaunch:
        self.launches.append((thread_id, model, expected_route_epoch))
        return ClaudeLaunch(
            cli_path=str(self.launcher),
            config_dir=str(self.config_dir),
            environment={"AI_ACCOUNT_ROUTE_MODE": "managed"},
            mode="managed",
            profile="synthetic-profile",
            account_ref="sha256:" + "a" * 64,
            model=model,
            route_epoch=expected_route_epoch or 7,
        )

    def promote(self, *, thread_id: str, launch: ClaudeLaunch) -> None:
        self.outcomes.append("success")
        return None

    def record_outcome(self, launch: ClaudeLaunch, outcome: str) -> None:
        self.outcomes.append(outcome)

    def rebind_after_limit(self, **_values: Any) -> int:
        return 8


def _runtime(tmp_path: Path) -> tuple[ClaudeRuntime, Capture, Capture]:
    cli = tmp_path / "claude"
    cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cli.chmod(0o700)
    config_dir = tmp_path / "claude-config"
    config_dir.mkdir()
    worker = tmp_path / "worker.mjs"
    worker.write_text("", encoding="utf-8")
    parent = Capture()
    core = Capture()
    runtime = ClaudeRuntime(
        claude_cli=str(cli),
        claude_config_dir=str(config_dir),
        worker_script=worker,
        parent=parent,  # type: ignore[arg-type]
        core=core,  # type: ignore[arg-type]
        store=BindingStore(tmp_path / "runtime"),
    )
    return runtime, parent, core


def test_binding_store_persists_only_routing_metadata(tmp_path: Path) -> None:
    cwd = tmp_path / "project"
    cwd.mkdir()
    store = BindingStore(tmp_path / "state")
    binding = store.bind("thread-1", "claude-fable-5", str(cwd), "max")
    assert store.get("thread-1") == binding
    assert binding.effort == "max"
    assert store.set_session("thread-1", "session-1").session_id == "session-1"
    persisted = store.path.read_text(encoding="utf-8")
    assert "prompt" not in persisted
    assert "completion" not in persisted
    assert "profile" not in persisted
    assert "account_ref" not in persisted
    with pytest.raises(ClaudeError, match="cannot change"):
        store.bind("thread-1", "claude-opus-5", str(cwd))


def test_ai_accounts_route_owns_model_and_resumes_same_native_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeWorker.instances.clear()
    monkeypatch.setattr(claude, "Worker", FakeWorker)
    launcher = tmp_path / "ai-account-claude-route"
    launcher.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    launcher.chmod(0o700)
    config_dir = tmp_path / "managed-claude"
    config_dir.mkdir()
    worker_script = tmp_path / "worker.mjs"
    worker_script.write_text("", encoding="utf-8")
    cwd = tmp_path / "project"
    cwd.mkdir()
    route = FakeRoute(launcher, config_dir)
    runtime = ClaudeRuntime(
        claude_cli=None,
        claude_config_dir=None,
        worker_script=worker_script,
        parent=Capture(),  # type: ignore[arg-type]
        core=Capture(),  # type: ignore[arg-type]
        store=BindingStore(tmp_path / "runtime"),
        route=route,  # type: ignore[arg-type]
    )
    runtime.store.bind("thread-1", "claude-opus-5", str(cwd))

    for index, expected_session in enumerate(("session-1", "session-1")):
        params: dict[str, Any] = {
            "threadId": "thread-1",
            "input": [{"type": "text", "text": "synthetic"}],
            "sandbox": "read-only",
            "approvalPolicy": "never",
        }
        if index == 0:
            params["effort"] = "xhigh"
        runtime.start_turn(
            "start",
            params,
        )
        worker = FakeWorker.instances[-1]
        assert worker.configuration["cliPath"] == str(launcher)
        assert worker.configuration["claudeConfigDir"] == str(config_dir)
        assert worker.configuration["launcherOwnsModel"] is True
        assert worker.configuration["routeEnvironment"] == {
            "AI_ACCOUNT_ROUTE_MODE": "managed"
        }
        assert worker.configuration["effort"] == "xhigh"
        worker.on_event(
            {"type": "init", "model": "claude-opus-5", "sessionId": expected_session}
        )
        worker.on_event({"type": "result", "failed": False, "result": "done"})

    assert route.launches == [
        ("thread-1", "claude-opus-5", None),
        ("thread-1", "claude-opus-5", 7),
    ]
    assert route.outcomes == ["success", "success"]
    binding = runtime.store.get("thread-1")
    assert binding is not None
    assert binding.session_id == "session-1"
    assert binding.route_epoch == 7
    assert binding.effort == "xhigh"


def test_claude_start_normalization_is_provider_bound() -> None:
    params = {
        "collaborationMode": {"settings": {"model": "claude-opus-5", "reasoning_effort": "max"}}
    }
    assert normalize_start(params) == "claude-opus-5"
    assert params["effort"] == "max"
    assert params["modelProvider"] == PROVIDER
    assert params["historyMode"] == "legacy"
    with pytest.raises(ClaudeError, match="unsupported Claude model"):
        normalize_start({"model": "claude-private-legacy"})


def test_runtime_projects_turn_tools_completion_and_core_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeWorker.instances.clear()
    monkeypatch.setattr(claude, "Worker", FakeWorker)
    runtime, parent, core = _runtime(tmp_path)
    cwd = tmp_path / "project"
    cwd.mkdir()
    runtime.store.bind("thread-1", "claude-fable-5", str(cwd))
    response = runtime.start_turn(
        9,
        {
            "threadId": "thread-1",
            "input": [{"type": "text", "text": "synthetic prompt"}],
            "effort": "max",
            "sandbox": "workspace-write",
            "approvalPolicy": "on-request",
            "clientUserMessageId": "client-1",
        },
    )
    assert response["id"] == 9
    worker = FakeWorker.instances[-1]
    assert worker.configuration["model"] == "claude-fable-5"
    assert worker.configuration["effort"] == "max"
    assert worker.configuration["resumeSessionId"] is None
    assert "WebSearch" not in worker.configuration["tools"]
    assert "WebFetch" not in worker.configuration["tools"]
    assert worker.configuration["sandbox"]["enabled"] is True
    assert worker.configuration["sandbox"]["filesystem"]["allowWrite"] == [str(cwd)]
    assert parent.values[0]["method"] == "thread/status/changed"
    assert parent.values[1]["method"] == "turn/started"
    projected = {"id": "thread-1", "status": {"type": "idle"}}
    assert runtime.project_core_thread(projected) is True
    assert projected["status"] == {"type": "active", "activeFlags": []}
    assert projected["turns"][0]["status"] == "inProgress"
    assert "modelConfirmation" not in projected["turns"][0]

    worker.on_event({"type": "init", "model": "claude-fable-5", "sessionId": "session-1"})
    confirmed = {"id": "thread-1", "status": {"type": "idle"}}
    assert runtime.project_core_thread(confirmed) is True
    assert confirmed["turns"][0]["modelProvider"] == PROVIDER
    assert confirmed["turns"][0]["model"] == "claude-fable-5"
    assert confirmed["turns"][0]["modelConfirmation"] == "provider-init"
    worker.on_event(
        {
            "type": "permission_request",
            "toolName": "Read",
            "toolUseID": "read-1",
            "input": {"file_path": "README.md"},
        }
    )
    assert worker.sent[-1] == {
        "type": "permission_response",
        "toolUseID": "read-1",
        "behavior": "allow",
    }
    worker.on_event(
        {
            "type": "permission_request",
            "toolName": "Write",
            "toolUseID": "write-outside",
            "input": {"file_path": str(tmp_path / "outside.txt"), "content": "synthetic"},
        }
    )
    assert worker.sent[-1]["behavior"] == "deny"
    assert "workspace-write sandbox" in worker.sent[-1]["message"]
    worker.on_event(
        {
            "type": "permission_request",
            "toolName": "Write",
            "toolUseID": "write-inside",
            "input": {"file_path": str(cwd / "inside.txt"), "content": "synthetic"},
        }
    )
    file_approval = next(
        value for value in parent.values if value.get("method") == "item/fileChange/requestApproval"
    )
    assert file_approval["params"]["startedAtMs"] > 0
    assert str(cwd / "inside.txt") in file_approval["params"]["reason"]
    assert runtime.handle_ui_response({"id": file_approval["id"], "result": {"decision": "accept"}})
    worker.on_event(
        {
            "type": "permission_request",
            "toolName": "Bash",
            "toolUseID": "bash-1",
            "input": {"command": "printf synthetic"},
        }
    )
    approval = next(
        value
        for value in parent.values
        if value.get("method") == "item/commandExecution/requestApproval"
    )
    assert approval["method"] == "item/commandExecution/requestApproval"
    assert approval["params"]["startedAtMs"] > 0
    assert approval["params"]["environmentId"] is None
    assert runtime.handle_ui_response(
        {"id": approval["id"], "result": {"decision": "acceptForSession"}}
    )
    assert worker.sent[-1]["behavior"] == "allow"
    worker.on_event(
        {
            "type": "tool_result",
            "blocks": [
                {
                    "type": "tool_result",
                    "tool_use_id": "bash-1",
                    "is_error": False,
                    "content": "synthetic",
                }
            ],
        }
    )
    worker.on_event({"type": "text_delta", "messageId": "message-1", "text": "done"})
    worker.on_event(
        {
            "type": "assistant",
            "messageId": "message-1",
            "blocks": [{"type": "text", "text": "done"}],
        }
    )
    worker.on_event({"type": "result", "failed": False, "result": "done"})

    assert runtime.store.get("thread-1").session_id == "session-1"  # type: ignore[union-attr]
    assert core.values == []
    completed = [value for value in parent.values if value.get("method") == "turn/completed"]
    assert completed[-1]["params"]["turn"]["status"] == "completed"
    assert completed[-1]["params"]["turn"]["modelProvider"] == PROVIDER
    assert completed[-1]["params"]["turn"]["model"] == "claude-fable-5"
    assert completed[-1]["params"]["turn"]["modelConfirmation"] == "provider-init"
    assert "thread-1" not in runtime._active
    assert "thread-1" not in runtime._turns
    assert not runtime._approvals
    assert worker.closed is True

    restarted = ClaudeRuntime(
        claude_cli=runtime.claude_cli,
        claude_config_dir=runtime.claude_config_dir,
        worker_script=runtime.worker_script,
        parent=Capture(),  # type: ignore[arg-type]
        core=Capture(),  # type: ignore[arg-type]
        store=BindingStore(tmp_path / "runtime"),
        history=HistoryStore(tmp_path / "runtime"),
    )
    restored = {"id": "thread-1", "status": {"type": "idle"}, "turns": []}
    assert restarted.project_core_thread(restored) is True
    assert len(restored["turns"]) == 1
    assert restored["turns"][0] == completed[-1]["params"]["turn"]
    assert restored["turns"][0]["items"][0]["type"] == "userMessage"
    assert restored["turns"][0]["items"][-1]["text"] == "done"


def test_network_enabled_turn_exposes_and_projects_native_web_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeWorker.instances.clear()
    monkeypatch.setattr(claude, "Worker", FakeWorker)
    runtime, parent, _core = _runtime(tmp_path)
    cwd = tmp_path / "project"
    cwd.mkdir()
    runtime.store.bind("thread-1", "claude-opus-5", str(cwd), "xhigh")
    runtime.start_turn(
        "start",
        {
            "threadId": "thread-1",
            "input": [{"type": "text", "text": "research"}],
            "sandbox": "danger-full-access",
            "approvalPolicy": "never",
        },
    )
    worker = FakeWorker.instances[-1]
    assert {"WebSearch", "WebFetch"} <= set(worker.configuration["tools"])

    worker.on_event(
        {
            "type": "permission_request",
            "toolName": "WebSearch",
            "toolUseID": "search-1",
            "input": {"query": "synthetic query"},
        }
    )
    assert worker.sent[-1] == {
        "type": "permission_response",
        "toolUseID": "search-1",
        "behavior": "allow",
    }
    started = [value for value in parent.values if value.get("method") == "item/started"]
    assert started[-1]["params"]["item"]["tool"] == "WebSearch"
    worker.on_event(
        {
            "type": "tool_result",
            "blocks": [
                {
                    "type": "tool_result",
                    "tool_use_id": "search-1",
                    "is_error": False,
                    "content": "synthetic result",
                }
            ],
        }
    )
    completed = [value for value in parent.values if value.get("method") == "item/completed"]
    assert completed[-1]["params"]["item"]["status"] == "completed"


def test_runtime_rejects_model_identity_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeWorker.instances.clear()
    monkeypatch.setattr(claude, "Worker", FakeWorker)
    runtime, parent, core = _runtime(tmp_path)
    cwd = tmp_path / "project"
    cwd.mkdir()
    runtime.store.bind("thread-1", "claude-opus-5", str(cwd))
    runtime.start_turn(
        "start",
        {
            "threadId": "thread-1",
            "input": [{"type": "text", "text": "synthetic"}],
            "sandbox": "read-only",
            "approvalPolicy": "on-request",
        },
    )
    FakeWorker.instances[-1].on_event(
        {"type": "init", "model": "claude-sonnet-5", "sessionId": "session-1"}
    )
    errors = [value for value in parent.values if value.get("method") == "error"]
    assert errors[-1]["params"]["willRetry"] is False
    assert core.values == []
    assert "thread-1" not in runtime._active


def test_user_interrupt_completes_as_interrupted_not_provider_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeWorker.instances.clear()
    monkeypatch.setattr(claude, "Worker", FakeWorker)
    runtime, parent, _core = _runtime(tmp_path)
    cwd = tmp_path / "project"
    cwd.mkdir()
    runtime.store.bind("thread-1", "claude-fable-5", str(cwd))
    runtime.start_turn(
        "start",
        {
            "threadId": "thread-1",
            "input": [{"type": "text", "text": "synthetic"}],
            "sandbox": "read-only",
            "approvalPolicy": "on-request",
        },
    )
    worker = FakeWorker.instances[-1]
    assert runtime.interrupt("interrupt", {"threadId": "thread-1"})["result"] == {}
    assert worker.interrupted is True
    worker.on_event({"type": "result", "failed": True, "result": ""})
    completed = [value for value in parent.values if value.get("method") == "turn/completed"]
    assert completed[-1]["params"]["turn"]["status"] == "interrupted"
    assert not [value for value in parent.values if value.get("method") == "error"]
    assert worker.closed is True


def test_steer_injects_user_input_into_the_active_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeWorker.instances.clear()
    monkeypatch.setattr(claude, "Worker", FakeWorker)
    runtime, parent, _core = _runtime(tmp_path)
    cwd = tmp_path / "project"
    cwd.mkdir()
    runtime.store.bind("thread-1", "claude-fable-5", str(cwd))
    with pytest.raises(ClaudeError, match="no active turn to steer"):
        runtime.steer("steer", {"threadId": "thread-1", "input": [{"type": "text", "text": "x"}]})
    started = runtime.start_turn(
        "start",
        {
            "threadId": "thread-1",
            "input": [{"type": "text", "text": "synthetic"}],
            "sandbox": "read-only",
            "approvalPolicy": "on-request",
        },
    )
    turn_id = started["result"]["turn"]["id"]
    worker = FakeWorker.instances[-1]
    with pytest.raises(ClaudeError, match=f"expected active turn id `other` but found `{turn_id}`"):
        runtime.steer(
            "steer",
            {
                "threadId": "thread-1",
                "expectedTurnId": "other",
                "input": [{"type": "text", "text": "wrong turn"}],
            },
        )

    response = runtime.steer(
        "steer",
        {
            "threadId": "thread-1",
            "expectedTurnId": turn_id,
            "clientUserMessageId": "client-2",
            "input": [{"type": "text", "text": "also check the tests"}],
        },
    )

    assert response == {"id": "steer", "result": {"turnId": turn_id}}
    assert worker.sent[-1] == {
        "type": "steer",
        "input": [{"type": "text", "text": "also check the tests"}],
    }
    steered = [
        value
        for value in parent.values
        if value.get("method") == "item/completed"
        and value["params"]["item"]["clientId"] == "client-2"
    ]
    assert steered[-1]["params"]["item"]["type"] == "userMessage"
    worker.on_event({"type": "result", "failed": False, "result": "done"})
    completed = [value for value in parent.values if value.get("method") == "turn/completed"]
    assert [
        item["clientId"]
        for item in completed[-1]["params"]["turn"]["items"]
        if item["type"] == "userMessage"
    ] == [None, "client-2"]


def test_interrupt_pauses_the_worker_without_killing_its_session(tmp_path: Path) -> None:
    script = tmp_path / "echo_worker.py"
    script.write_text(
        "import sys\nfor line in sys.stdin:\n    sys.stdout.write(line)\n    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    events: list[dict[str, Any]] = []
    worker = claude.Worker(sys.executable, script, {"type": "configuration"}, events.append)
    try:
        worker.interrupt()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and {"type": "interrupt"} not in events:
            time.sleep(0.01)
        assert {"type": "interrupt"} in events
        assert worker.process.poll() is None
    finally:
        worker.close()
    assert worker.process.poll() == 0


def test_worker_close_runs_outside_runtime_event_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeWorker.instances.clear()
    monkeypatch.setattr(claude, "Worker", FakeWorker)
    runtime, _parent, _core = _runtime(tmp_path)
    cwd = tmp_path / "project"
    cwd.mkdir()
    runtime.store.bind("thread-1", "claude-fable-5", str(cwd))
    runtime.start_turn(
        "start",
        {
            "threadId": "thread-1",
            "input": [{"type": "text", "text": "synthetic"}],
            "sandbox": "read-only",
            "approvalPolicy": "on-request",
        },
    )
    worker = FakeWorker.instances[-1]
    lock_was_available: list[bool] = []

    def check_lock() -> None:
        def acquire_from_other_thread() -> None:
            acquired = runtime._lock.acquire(timeout=0.2)
            lock_was_available.append(acquired)
            if acquired:
                runtime._lock.release()

        probe = threading.Thread(target=acquire_from_other_thread)
        probe.start()
        probe.join()
        worker.closed = True

    monkeypatch.setattr(worker, "close", check_lock)
    worker.on_event({"type": "result", "failed": False, "result": "done"})
    assert lock_was_available == [True]
    assert worker.closed is True


def test_permission_contract_fails_closed_and_disables_unsandboxed_commands(
    tmp_path: Path,
) -> None:
    cwd = tmp_path / "project"
    cwd.mkdir()
    read_only = permission_contract(
        {"sandbox": "read-only", "approvalPolicy": "on-request"}, str(cwd)
    )
    assert read_only["mode"] == "readOnly"
    assert read_only["network_access"] is False
    assert read_only["sdk"]["failIfUnavailable"] is True
    assert read_only["sdk"]["allowUnsandboxedCommands"] is False
    assert read_only["sdk"]["filesystem"]["allowWrite"] == []
    with pytest.raises(ClaudeError, match="no translatable"):
        permission_contract({"approvalPolicy": "on-request"}, str(cwd))


@pytest.mark.parametrize(
    ("profile", "mode"),
    (
        (":danger-full-access", "dangerFullAccess"),
        (":workspace", "workspaceWrite"),
        (":read-only", "readOnly"),
    ),
)
def test_permission_contract_translates_builtin_permission_profiles(
    tmp_path: Path, profile: str, mode: str
) -> None:
    cwd = tmp_path / "project"
    cwd.mkdir()

    contract = permission_contract(
        {"permissions": profile, "approvalPolicy": "on-request"}, str(cwd)
    )

    assert contract["mode"] == mode
    assert contract["network_access"] is (mode == "dangerFullAccess")
    with pytest.raises(ClaudeError, match="no translatable"):
        permission_contract(
            {"permissions": "custom-profile", "approvalPolicy": "on-request"},
            str(cwd),
        )


def test_permission_contract_accepts_null_runtime_workspace_roots(
    tmp_path: Path,
) -> None:
    cwd = tmp_path / "project"
    cwd.mkdir()

    contract = permission_contract(
        {
            "sandboxPolicy": {
                "type": "workspaceWrite",
                "networkAccess": False,
                "writableRoots": [],
            },
            "runtimeWorkspaceRoots": None,
            "approvalPolicy": "on-request",
        },
        str(cwd),
    )

    assert contract["writable_roots"] == [str(cwd)]


def test_permission_contract_translates_canonical_permission_profiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd = tmp_path / "project"
    cwd.mkdir()
    extra = tmp_path / "extra"
    extra.mkdir()
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    monkeypatch.setenv("TMPDIR", str(tmpdir))
    managed = {
        "type": "managed",
        "file_system": {
            "type": "restricted",
            "entries": [
                {
                    "path": {"type": "special", "value": {"kind": "root"}},
                    "access": "read",
                },
                {
                    "path": {
                        "type": "special",
                        "value": {"kind": "project_roots", "subpath": None},
                    },
                    "access": "write",
                },
                {
                    "path": {
                        "type": "special",
                        "value": {"kind": "project_roots", "subpath": ".git"},
                    },
                    "access": "read",
                },
                {
                    "path": {"type": "special", "value": {"kind": "tmpdir"}},
                    "access": "write",
                },
            ],
        },
        "network": "restricted",
    }

    contract = permission_contract(
        {
            "permissions": managed,
            "runtimeWorkspaceRoots": [str(extra)],
            "approvalPolicy": "on-request",
        },
        str(cwd),
    )

    assert contract["mode"] == "workspaceWrite"
    assert contract["network_access"] is False
    assert contract["writable_roots"] == [str(cwd), str(extra), str(tmpdir)]
    assert contract["sdk"]["filesystem"]["denyWrite"] == [
        str(cwd / ".git"),
        str(extra / ".git"),
    ]
    assert contract["sdk"]["network"]["strictAllowlist"] is True

    external = permission_contract(
        {
            "permissionProfile": {"type": "external", "network": "restricted"},
            "approvalPolicy": "never",
        },
        str(cwd),
    )
    assert external["mode"] == "externalSandbox"
    assert external["network_access"] is False
    assert external["sdk"]["filesystem"] == {"skipFileSystemIsolation": True}

    disabled = permission_contract(
        {"permissions": {"type": "disabled"}, "approvalPolicy": "never"},
        str(cwd),
    )
    assert disabled["mode"] == "dangerFullAccess"
    assert disabled["network_access"] is True
    assert disabled["sdk"] == {"enabled": False}

    with pytest.raises(ClaudeError, match="unsupported Codex permission profile"):
        permission_contract(
            {"permissions": {"type": "future"}, "approvalPolicy": "never"},
            str(cwd),
        )
