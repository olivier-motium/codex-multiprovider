from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, BinaryIO

from ..catalog import CLAUDE_MODELS
from ..paths import runtime_root
from ..protocol import LockedWriter, decode_frame
from ..security import (
    SecurityError,
    atomic_json,
    ensure_private_directory,
    read_json,
)
from .claude_policy import ClaudeError, path_within, permission_contract, policy_path
from .claude_route import AIAccountsClaudeRoute, ClaudeLaunch, ClaudeRouteError

PROVIDER = "claude-code-local"
EFFORTS = {"low", "medium", "high", "xhigh", "max"}
READ_ONLY_TOOLS = {"Read", "Glob", "Grep"}
WEB_TOOLS = {"WebFetch", "WebSearch"}
WRITE_TOOLS = {"Write", "Edit", "MultiEdit"}
COMMAND_TOOLS = {"Bash"}
ENABLED_TOOLS = sorted(READ_ONLY_TOOLS | WEB_TOOLS | WRITE_TOOLS | COMMAND_TOOLS)
INTERRUPT_GRACE = 60.0


@dataclass(frozen=True)
class Binding:
    thread_id: str
    model: str
    cwd: str
    effort: str | None = None
    session_id: str | None = None
    route_epoch: int | None = None


class BindingStore:
    SCHEMA = 3

    def __init__(self, root: Path | None = None) -> None:
        self.root = ensure_private_directory(root or runtime_root())
        self.path = self.root / "claude-bindings.json"
        self.lock_path = self.root / "claude-bindings.lock"

    def _locked(self) -> BinaryIO:
        handle = self.lock_path.open("a+b")
        os.chmod(self.lock_path, 0o600)
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        return handle

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema": self.SCHEMA, "threads": {}}
        value = read_json(self.path)
        if value.get("schema") not in {1, 2, self.SCHEMA} or not isinstance(
            value.get("threads"), dict
        ):
            raise SecurityError("unsupported Claude binding schema")
        return {"schema": self.SCHEMA, "threads": value["threads"]}

    @staticmethod
    def _binding(value: object) -> Binding | None:
        if not isinstance(value, dict):
            return None
        thread_id = value.get("thread_id")
        model = value.get("model")
        cwd = value.get("cwd")
        effort = value.get("effort")
        session_id = value.get("session_id")
        route_epoch = value.get("route_epoch")
        if (
            not isinstance(thread_id, str)
            or model not in CLAUDE_MODELS
            or not isinstance(cwd, str)
            or (effort is not None and effort not in EFFORTS)
            or (session_id is not None and not isinstance(session_id, str))
            or (
                route_epoch is not None
                and (
                    isinstance(route_epoch, bool)
                    or not isinstance(route_epoch, int)
                    or route_epoch < 1
                )
            )
        ):
            return None
        return Binding(
            thread_id=thread_id,
            model=model,
            cwd=cwd,
            effort=effort,
            session_id=session_id,
            route_epoch=route_epoch,
        )

    def get(self, thread_id: str) -> Binding | None:
        with self._locked():
            return self._binding(self._read()["threads"].get(thread_id))

    def all(self) -> dict[str, Binding]:
        with self._locked():
            values = self._read()["threads"]
            return {
                key: binding
                for key, value in values.items()
                if (binding := self._binding(value)) is not None
            }

    def bind(self, thread_id: str, model: str, cwd: str, effort: str | None = None) -> Binding:
        if model not in CLAUDE_MODELS:
            raise ClaudeError("unsupported Claude model")
        if effort is not None and effort not in EFFORTS:
            raise ClaudeError(f"unsupported Claude effort: {effort}")
        resolved_cwd = str(Path(cwd).expanduser().resolve(strict=True))
        with self._locked():
            state = self._read()
            current = self._binding(state["threads"].get(thread_id))
            if current and (current.model != model or current.cwd != resolved_cwd):
                raise ClaudeError("Claude task binding cannot change model or working directory")
            binding = current or Binding(thread_id, model, resolved_cwd, effort)
            if current is not None and effort is not None and current.effort != effort:
                binding = replace(current, effort=effort)
            state["threads"][thread_id] = binding.__dict__
            atomic_json(self.path, state)
            return binding

    def set_session(self, thread_id: str, session_id: str) -> Binding:
        if not session_id or len(session_id) > 256:
            raise ClaudeError("Claude returned an invalid session id")
        with self._locked():
            state = self._read()
            binding = self._binding(state["threads"].get(thread_id))
            if binding is None:
                raise ClaudeError("Claude task has no durable binding")
            updated = replace(binding, session_id=session_id)
            state["threads"][thread_id] = updated.__dict__
            atomic_json(self.path, state)
            return updated

    def set_effort(self, thread_id: str, effort: str) -> Binding:
        if effort not in EFFORTS:
            raise ClaudeError(f"unsupported Claude effort: {effort}")
        with self._locked():
            state = self._read()
            binding = self._binding(state["threads"].get(thread_id))
            if binding is None:
                raise ClaudeError("Claude task has no durable binding")
            updated = replace(binding, effort=effort)
            state["threads"][thread_id] = updated.__dict__
            atomic_json(self.path, state)
            return updated

    def set_route_epoch(self, thread_id: str, route_epoch: int) -> Binding:
        if isinstance(route_epoch, bool) or not isinstance(route_epoch, int) or route_epoch < 1:
            raise ClaudeError("AI Accounts returned an invalid route epoch")
        with self._locked():
            state = self._read()
            binding = self._binding(state["threads"].get(thread_id))
            if binding is None:
                raise ClaudeError("Claude task has no durable binding")
            updated = replace(binding, route_epoch=route_epoch)
            state["threads"][thread_id] = updated.__dict__
            atomic_json(self.path, state)
            return updated


class HistoryStore:
    SCHEMA = 1
    MAX_TURNS_PER_THREAD = 256

    def __init__(self, root: Path | None = None) -> None:
        self.root = ensure_private_directory(root or runtime_root())
        self.path = self.root / "claude-history.json"
        self.lock_path = self.root / "claude-history.lock"

    def _locked(self) -> BinaryIO:
        handle = self.lock_path.open("a+b")
        os.chmod(self.lock_path, 0o600)
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        return handle

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema": self.SCHEMA, "threads": {}}
        value = read_json(self.path)
        if value.get("schema") != self.SCHEMA or not isinstance(
            value.get("threads"), dict
        ):
            raise SecurityError("unsupported Claude history schema")
        return value

    def get(self, thread_id: str) -> list[dict[str, Any]]:
        with self._locked():
            turns = self._read()["threads"].get(thread_id, [])
        if not isinstance(turns, list):
            return []
        return json.loads(json.dumps([turn for turn in turns if isinstance(turn, dict)]))

    def append(self, thread_id: str, turn: dict[str, Any]) -> None:
        turn_id = turn.get("id")
        if not isinstance(turn_id, str) or not turn_id:
            raise ClaudeError("Claude completed a turn without a stable id")
        stored_turn = json.loads(json.dumps(turn))
        with self._locked():
            state = self._read()
            existing = state["threads"].get(thread_id, [])
            turns = [
                value
                for value in (existing if isinstance(existing, list) else [])
                if isinstance(value, dict) and value.get("id") != turn_id
            ]
            turns.append(stored_turn)
            state["threads"][thread_id] = turns[-self.MAX_TURNS_PER_THREAD :]
            atomic_json(self.path, state)


@dataclass
class Turn:
    thread_id: str
    turn_id: str
    model: str
    effort: str
    cwd: str
    input: list[dict[str, Any]]
    sandbox_mode: str
    approval_policy: str
    network_access: bool
    writable_roots: tuple[str, ...]
    sdk_sandbox: dict[str, Any]
    started_ms: int
    session_id: str | None = None
    route_launch: ClaudeLaunch | None = None
    items: list[dict[str, Any]] = field(default_factory=list)
    tool_items: dict[str, dict[str, Any]] = field(default_factory=dict)
    text_items: dict[str, dict[str, Any]] = field(default_factory=dict)
    final_text: str = ""
    provider_outcome: str | None = None
    provider_confirmed: bool = False
    terminal: bool = False
    interrupted: bool = False

    def object(self, status: str, error: dict[str, Any] | None = None) -> dict[str, Any]:
        completed_ms = int(time.time() * 1000) if status != "inProgress" else None
        value = {
            "id": self.turn_id,
            "items": json.loads(json.dumps(self.items)),
            "itemsView": "full",
            "status": status,
            "error": error,
            "startedAt": self.started_ms // 1000,
            "completedAt": completed_ms // 1000 if completed_ms else None,
            "durationMs": completed_ms - self.started_ms if completed_ms else None,
        }
        if self.provider_confirmed:
            value.update(
                {
                    "modelProvider": PROVIDER,
                    "model": self.model,
                    "modelConfirmation": "provider-init",
                }
            )
        return value


class Worker:
    def __init__(
        self,
        executable: str,
        script: Path,
        configuration: dict[str, Any],
        on_event: Callable[[dict[str, Any]], None],
    ) -> None:
        self.process = subprocess.Popen(
            [executable, str(script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_worker_environment(),
            start_new_session=True,
        )
        if self.process.stdin is None or self.process.stdout is None:
            raise ClaudeError("Claude worker did not expose stdio")
        self.writer = LockedWriter(self.process.stdin)
        self.on_event = on_event
        self.writer.send(configuration)
        self.reader = threading.Thread(target=self._read, name="claude-worker-reader", daemon=True)
        self.reader.start()
        if self.process.stderr is not None:
            threading.Thread(
                target=self._drain_stderr,
                args=(self.process.stderr,),
                name="claude-worker-stderr",
                daemon=True,
            ).start()

    def _read(self) -> None:
        assert self.process.stdout is not None
        try:
            for raw in self.process.stdout:
                self.on_event(decode_frame(raw))
        except Exception as error:
            self.on_event({"type": "worker_error", "message": str(error)})
        finally:
            code = self.process.wait()
            if code:
                self.on_event(
                    {"type": "worker_error", "message": f"Claude worker exited with {code}"}
                )

    def send(self, value: dict[str, Any]) -> None:
        self.writer.send(value)

    def interrupt(self) -> None:
        """Pause the provider turn without killing the session it lives in."""
        with suppress(BrokenPipeError, OSError):
            self.send({"type": "interrupt"})
        wedged = threading.Timer(INTERRUPT_GRACE, self._terminate_group, (signal.SIGTERM,))
        wedged.daemon = True
        wedged.start()

    def close(self) -> None:
        if self.process.poll() is not None:
            return
        try:
            assert self.process.stdin is not None
            self.process.stdin.close()
            self.process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self._terminate_group(signal.SIGTERM)
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._terminate_group(signal.SIGKILL)
                self.process.wait(timeout=2)

    def abort(self) -> None:
        self._terminate_group(signal.SIGKILL)

    def _terminate_group(self, sig: signal.Signals) -> None:
        if self.process.poll() is not None:
            return
        try:
            os.killpg(self.process.pid, sig)
        except ProcessLookupError:
            return

    @staticmethod
    def _drain_stderr(stream: BinaryIO) -> None:
        try:
            while stream.read(65536):
                pass
        except OSError:
            return


@dataclass
class PendingApproval:
    tool_use_id: str
    worker: Worker


class ClaudeRuntime:
    def __init__(
        self,
        *,
        claude_cli: str | None,
        claude_config_dir: str | None,
        worker_script: Path,
        parent: LockedWriter,
        core: LockedWriter,
        store: BindingStore | None = None,
        history: HistoryStore | None = None,
        route: AIAccountsClaudeRoute | None = None,
    ) -> None:
        if route is None and (claude_cli is None or claude_config_dir is None):
            raise ClaudeError("Claude requires AI Accounts routing or a local profile")
        self.claude_cli = (
            str(Path(claude_cli).expanduser().resolve(strict=True)) if claude_cli else None
        )
        self.claude_config_dir = (
            str(Path(claude_config_dir).expanduser().resolve(strict=True))
            if claude_config_dir
            else None
        )
        self.route = route
        self.node = shutil.which("node")
        if self.node is None:
            raise ClaudeError("Node.js is required for Claude models")
        self.worker_script = worker_script.resolve(strict=True)
        self.parent = parent
        self.core = core
        self.store = store or BindingStore()
        self.history = history or HistoryStore(self.store.root)
        self._lock = threading.RLock()
        self._turns: dict[str, list[Turn]] = {}
        self._active: dict[str, tuple[Turn, Worker]] = {}
        self._approvals: dict[str, PendingApproval] = {}

    def supports(self, model: str) -> bool:
        return model in CLAUDE_MODELS and (
            self.route is None or self.route.supports(model)
        )

    def close(self) -> None:
        with self._lock:
            workers = {worker for _turn, worker in self._active.values()}
            self._active.clear()
            self._approvals.clear()
        for worker in workers:
            worker.close()

    def abort(self) -> None:
        with self._lock:
            workers = {worker for _turn, worker in self._active.values()}
            self._active.clear()
            self._approvals.clear()
            self._turns.clear()
        for worker in workers:
            worker.abort()

    def is_thread(self, thread_id: object) -> bool:
        return isinstance(thread_id, str) and self.store.get(thread_id) is not None

    def bind_core_thread(
        self, thread: dict[str, Any], model: str, cwd: str, effort: str | None = None
    ) -> None:
        thread_id = thread.get("id")
        if not isinstance(thread_id, str):
            raise ClaudeError("signed core returned a Claude task without an id")
        self.store.bind(thread_id, model, cwd, effort)

    def project_core_thread(self, thread: object) -> bool:
        if not isinstance(thread, dict) or not isinstance(thread.get("id"), str):
            return False
        binding = self.store.get(thread["id"])
        if binding is None:
            return False
        changed = thread.get("modelProvider") != PROVIDER or thread.get("model") != binding.model
        thread["modelProvider"] = PROVIDER
        thread["model"] = binding.model
        existing = thread.get("turns")
        projected = [*(existing if isinstance(existing, list) else [])]
        seen = {
            turn.get("id")
            for turn in projected
            if isinstance(turn, dict) and isinstance(turn.get("id"), str)
        }
        for turn in self.history.get(binding.thread_id):
            if turn.get("id") not in seen:
                projected.append(turn)
                seen.add(turn.get("id"))
        with self._lock:
            turns = [turn for turn in self._turns.get(binding.thread_id, []) if not turn.terminal]
            if turns:
                for turn in turns:
                    if turn.turn_id not in seen:
                        projected.append(turn.object("inProgress"))
                        seen.add(turn.turn_id)
                thread["status"] = {"type": "active", "activeFlags": []}
                changed = True
        if projected != (existing if isinstance(existing, list) else []):
            thread["turns"] = projected
            changed = True
        return changed

    def start_turn(self, request_id: object, params: dict[str, Any]) -> dict[str, Any]:
        thread_id = params.get("threadId")
        if not isinstance(thread_id, str):
            raise ClaudeError("Claude turn has no thread id")
        binding = self.store.get(thread_id)
        if binding is None:
            raise ClaudeError("Claude turn has no durable task binding")
        effort = _effort(params, binding.effort)
        if binding.effort != effort:
            binding = self.store.set_effort(thread_id, effort)
        policy = permission_contract(params, binding.cwd)
        input_value = params.get("input")
        if not isinstance(input_value, list) or not input_value:
            raise ClaudeError("Claude turn has no supported input")
        with self._lock:
            if thread_id in self._active:
                raise ClaudeError("a Claude turn is already active for this task")
            turn = Turn(
                thread_id=thread_id,
                turn_id=str(uuid.uuid4()),
                model=binding.model,
                effort=effort,
                cwd=binding.cwd,
                input=json.loads(json.dumps(input_value)),
                sandbox_mode=policy["mode"],
                approval_policy=policy["approval"],
                network_access=policy["network_access"],
                writable_roots=tuple(policy["writable_roots"]),
                sdk_sandbox=policy["sdk"],
                started_ms=int(time.time() * 1000),
                session_id=binding.session_id,
            )
            if self.route is not None:
                try:
                    launch = self.route.launch(
                        thread_id=thread_id,
                        model=binding.model,
                        expected_route_epoch=binding.route_epoch,
                    )
                except ClaudeRouteError as error:
                    raise ClaudeError(str(error)) from error
                turn.route_launch = launch
                if launch.route_epoch is not None:
                    binding = self.store.set_route_epoch(thread_id, launch.route_epoch)
            self._turns.setdefault(thread_id, []).append(turn)
            configuration = {
                "cliPath": (
                    turn.route_launch.cli_path if turn.route_launch else self.claude_cli
                ),
                "claudeConfigDir": (
                    turn.route_launch.config_dir
                    if turn.route_launch
                    else self.claude_config_dir
                ),
                "model": binding.model,
                "effort": effort,
                "cwd": binding.cwd,
                "input": turn.input,
                "tools": sorted(
                    set(ENABLED_TOOLS)
                    if turn.network_access
                    else set(ENABLED_TOOLS) - WEB_TOOLS
                ),
                "resumeSessionId": binding.session_id,
                "sandbox": turn.sdk_sandbox,
                "launcherOwnsModel": turn.route_launch is not None,
                "routeEnvironment": (
                    turn.route_launch.environment if turn.route_launch else {}
                ),
            }
            event_gate = threading.Event()

            def handle_event(event: dict[str, Any]) -> None:
                event_gate.wait()
                self._event(turn, event)

            try:
                worker = Worker(self.node, self.worker_script, configuration, handle_event)
            except Exception:
                self._turns[thread_id].remove(turn)
                if not self._turns[thread_id]:
                    self._turns.pop(thread_id)
                raise
            self._active[thread_id] = (turn, worker)
        self._notify(
            "thread/status/changed",
            {"threadId": thread_id, "status": {"type": "active", "activeFlags": []}},
        )
        self._notify("turn/started", {"threadId": thread_id, "turn": turn.object("inProgress")})
        user_item = {
            "type": "userMessage",
            "id": _stable_id(thread_id, turn.turn_id, "user"),
            "content": turn.input,
            "clientId": params.get("clientUserMessageId"),
        }
        with self._lock:
            turn.items.append(user_item)
        self._item("item/started", turn, user_item)
        self._item("item/completed", turn, user_item)
        event_gate.set()
        return {"id": request_id, "result": {"turn": turn.object("inProgress")}}

    def interrupt(self, request_id: object, params: dict[str, Any]) -> dict[str, Any]:
        thread_id = params.get("threadId")
        with self._lock:
            active = self._active.get(thread_id) if isinstance(thread_id, str) else None
            if active is not None:
                active[0].interrupted = True
        if active is not None:
            active[1].interrupt()
        return {"id": request_id, "result": {}}

    def steer(self, request_id: object, params: dict[str, Any]) -> dict[str, Any]:
        thread_id = params.get("threadId")
        input_value = params.get("input")
        if not isinstance(input_value, list) or not input_value:
            raise ClaudeError("input must not be empty")
        with self._lock:
            active = self._active.get(thread_id) if isinstance(thread_id, str) else None
            if active is None:
                raise ClaudeError("no active turn to steer")
            turn, worker = active
            expected = params.get("expectedTurnId")
            if isinstance(expected, str) and expected != turn.turn_id:
                raise ClaudeError(
                    f"expected active turn id `{expected}` but found `{turn.turn_id}`"
                )
            item = {
                "type": "userMessage",
                "id": _stable_id(turn.thread_id, turn.turn_id, f"steer:{len(turn.items)}"),
                "content": json.loads(json.dumps(input_value)),
                "clientId": params.get("clientUserMessageId"),
            }
            turn.items.append(item)
        worker.send({"type": "steer", "input": item["content"]})
        self._item("item/started", turn, item)
        self._item("item/completed", turn, item)
        return {"id": request_id, "result": {"turnId": turn.turn_id}}

    def handle_ui_response(self, message: dict[str, Any]) -> bool:
        request_id = message.get("id")
        if not isinstance(request_id, str) or not request_id.startswith("cmp-ui:"):
            return False
        with self._lock:
            pending = self._approvals.pop(request_id, None)
        if pending is None:
            return True
        result = message.get("result")
        decision = result.get("decision") if isinstance(result, dict) else None
        allow = decision in {"accept", "acceptForSession"}
        pending.worker.send(
            {
                "type": "permission_response",
                "toolUseID": pending.tool_use_id,
                "behavior": "allow" if allow else "deny",
                "message": "" if allow else "User declined the Claude action.",
                "decisionClassification": (
                    "user_permanent" if decision == "acceptForSession" else "user_temporary"
                ),
            }
        )
        return True

    def _event(self, turn: Turn, event: dict[str, Any]) -> None:
        if event.get("type") == "result":
            self._route_result(turn, event)
        worker: Worker | None
        with self._lock:
            worker = self._locked_event(turn, event)
        if worker is not None:
            worker.close()

    def _locked_event(self, turn: Turn, event: dict[str, Any]) -> Worker | None:
        if turn.terminal:
            return None
        kind = event.get("type")
        if kind == "init":
            model = event.get("model")
            session_id = event.get("sessionId")
            if model != turn.model or not isinstance(session_id, str):
                return self._fail(turn, "Claude initialized with an unexpected model or session")
            turn.provider_confirmed = True
            turn.session_id = session_id
            self.store.set_session(turn.thread_id, session_id)
        elif kind == "text_delta":
            delta = event.get("text")
            if isinstance(delta, str) and delta:
                source_id = event.get("messageId")
                if not isinstance(source_id, str) or not source_id:
                    source_id = "assistant-stream"
                item = self._text_item(turn, source_id)
                item["text"] += delta
                self._notify(
                    "item/agentMessage/delta",
                    {
                        "threadId": turn.thread_id,
                        "turnId": turn.turn_id,
                        "itemId": item["id"],
                        "delta": delta,
                    },
                )
        elif kind == "assistant":
            outcome = _provider_outcome(event.get("error"))
            if outcome is not None:
                turn.provider_outcome = outcome
            text = "\n".join(
                block.get("text", "")
                for block in event.get("blocks", [])
                if isinstance(block, dict) and block.get("type") == "text"
            )
            if text:
                source_id = event.get("messageId")
                if not isinstance(source_id, str) or not source_id:
                    source_id = "assistant-final"
                item = self._text_item(turn, source_id)
                if text != item["text"]:
                    delta = text[len(item["text"]) :] if text.startswith(item["text"]) else text
                    item["text"] = text
                    if delta:
                        self._notify(
                            "item/agentMessage/delta",
                            {
                                "threadId": turn.thread_id,
                                "turnId": turn.turn_id,
                                "itemId": item["id"],
                                "delta": delta,
                            },
                        )
                turn.final_text = text
        elif kind == "permission_request":
            self._permission(turn, event)
        elif kind == "provider_outcome":
            outcome = event.get("outcome")
            if outcome in {"credits", "rate_limit", "unentitled"}:
                turn.provider_outcome = outcome
        elif kind == "tool_result":
            self._tool_result(turn, event)
        elif kind == "result":
            if event.get("failed"):
                if turn.interrupted:
                    return self._finish_interrupted(turn)
                else:
                    return self._fail(turn, "Claude provider returned a failed result")
            else:
                result_text = event.get("result")
                if isinstance(result_text, str) and result_text and not turn.final_text:
                    turn.final_text = result_text
                    self._text_item(turn, "assistant-result")["text"] = result_text
                return self._complete(turn)
        elif kind == "worker_error":
            if turn.interrupted:
                return self._finish_interrupted(turn)
            else:
                return self._fail(turn, str(event.get("message") or "Claude worker failed"))
        return None

    def _route_result(self, turn: Turn, event: dict[str, Any]) -> None:
        if self.route is None or turn.route_launch is None or turn.interrupted:
            return
        failed = event.get("failed") is True
        outcome = (
            turn.provider_outcome
            or _provider_outcome(event.get("providerError"))
            or _provider_outcome(event.get("stopReason"))
            or _provider_outcome(event.get("result"))
        )
        if not failed:
            outcome = "success"
        if outcome is None:
            return
        try:
            if outcome == "success":
                managed = self.route.promote(
                    thread_id=turn.thread_id,
                    launch=turn.route_launch,
                )
                if managed is not None and managed.route_epoch is not None:
                    self.store.set_route_epoch(turn.thread_id, managed.route_epoch)
                return
            self.route.record_outcome(turn.route_launch, outcome)
            if (
                outcome in {"credits", "rate_limit"}
                and turn.session_id
                and turn.route_launch.mode == "managed"
            ):
                epoch = self.route.rebind_after_limit(
                    thread_id=turn.thread_id,
                    launch=turn.route_launch,
                    claude_session_id=turn.session_id,
                )
                if epoch is not None:
                    self.store.set_route_epoch(turn.thread_id, epoch)
        except (ClaudeRouteError, ClaudeError, OSError):
            # Never replay a provider turn merely because route bookkeeping
            # failed. The next turn revalidates the route and fails closed.
            return

    def _text_item(self, turn: Turn, source_id: str) -> dict[str, Any]:
        if source_id not in turn.text_items:
            item = {
                "type": "agentMessage",
                "id": _stable_id(turn.thread_id, turn.turn_id, source_id),
                "text": "",
            }
            turn.text_items[source_id] = item
            turn.items.append(item)
            self._item("item/started", turn, item)
        return turn.text_items[source_id]

    def _permission(self, turn: Turn, event: dict[str, Any]) -> None:
        tool_name = event.get("toolName")
        tool_use_id = event.get("toolUseID")
        input_value = event.get("input")
        with self._lock:
            active = self._active.get(turn.thread_id)
        if (
            active is None
            or not isinstance(tool_name, str)
            or not isinstance(tool_use_id, str)
            or not isinstance(input_value, dict)
        ):
            return
        worker = active[1]
        policy_error = self._tool_policy_error(turn, tool_name, input_value)
        if policy_error:
            worker.send(
                {
                    "type": "permission_response",
                    "toolUseID": tool_use_id,
                    "behavior": "deny",
                    "message": policy_error,
                }
            )
            return
        if tool_name in READ_ONLY_TOOLS:
            worker.send(
                {"type": "permission_response", "toolUseID": tool_use_id, "behavior": "allow"}
            )
            return
        if tool_name in WEB_TOOLS:
            item = {
                "type": "dynamicToolCall",
                "id": _stable_id(turn.thread_id, turn.turn_id, tool_use_id),
                "tool": tool_name,
                "arguments": input_value,
                "status": "inProgress",
            }
            turn.items.append(item)
            turn.tool_items[tool_use_id] = item
            self._item("item/started", turn, item)
            worker.send(
                {"type": "permission_response", "toolUseID": tool_use_id, "behavior": "allow"}
            )
            return
        if turn.approval_policy == "never":
            worker.send(
                {"type": "permission_response", "toolUseID": tool_use_id, "behavior": "allow"}
            )
            return
        item = {
            "type": "dynamicToolCall",
            "id": _stable_id(turn.thread_id, turn.turn_id, tool_use_id),
            "tool": tool_name,
            "arguments": input_value,
            "status": "inProgress",
        }
        turn.items.append(item)
        turn.tool_items[tool_use_id] = item
        self._item("item/started", turn, item)
        request_id = f"cmp-ui:{uuid.uuid4()}"
        pending = PendingApproval(tool_use_id, worker)
        with self._lock:
            self._approvals[request_id] = pending
        if tool_name in COMMAND_TOOLS:
            method = "item/commandExecution/requestApproval"
            params = {
                "threadId": turn.thread_id,
                "turnId": turn.turn_id,
                "itemId": item["id"],
                "approvalId": request_id,
                "startedAtMs": int(time.time() * 1000),
                "environmentId": None,
                "command": str(input_value.get("command", "")),
                "cwd": turn.cwd,
                "reason": "Claude Code requests command execution",
                "availableDecisions": ["accept", "acceptForSession", "decline", "cancel"],
            }
        elif tool_name in WRITE_TOOLS:
            method = "item/fileChange/requestApproval"
            target = input_value.get("file_path", input_value.get("filePath", "unknown path"))
            params = {
                "threadId": turn.thread_id,
                "turnId": turn.turn_id,
                "itemId": item["id"],
                "startedAtMs": int(time.time() * 1000),
                "reason": f"Claude Code requests {tool_name} for {target}",
                "grantRoot": None,
            }
        self.parent.send({"id": request_id, "method": method, "params": params})

    @staticmethod
    def _tool_policy_error(turn: Turn, tool_name: str, input_value: dict[str, Any]) -> str | None:
        if tool_name not in ENABLED_TOOLS:
            return "Tool is not enabled by the Codex bridge."
        if tool_name in WEB_TOOLS and not turn.network_access:
            return "The Codex sandbox denies network access."
        if tool_name not in WRITE_TOOLS:
            return None
        if turn.sandbox_mode == "readOnly":
            return "The Codex read-only sandbox denies file changes."
        raw_path = input_value.get("file_path", input_value.get("filePath"))
        if not isinstance(raw_path, str) or not raw_path:
            return "Claude file change has no stable path."
        target = policy_path(raw_path, turn.cwd)
        if turn.sandbox_mode == "workspaceWrite" and not any(
            path_within(target, Path(root)) for root in turn.writable_roots
        ):
            return "The Codex workspace-write sandbox denies this file path."
        return None

    def _tool_result(self, turn: Turn, event: dict[str, Any]) -> None:
        blocks = event.get("blocks")
        if not isinstance(blocks, list):
            return
        for block in blocks:
            if not isinstance(block, dict):
                continue
            tool_use_id = block.get("tool_use_id")
            item = turn.tool_items.get(tool_use_id) if isinstance(tool_use_id, str) else None
            if item is None or item.get("status") != "inProgress":
                continue
            item["status"] = "failed" if block.get("is_error") is True else "completed"
            item["output"] = block.get("content", "")
            self._item("item/completed", turn, item)

    def _complete(self, turn: Turn) -> Worker | None:
        for item in turn.text_items.values():
            self._item("item/completed", turn, item)
        turn.terminal = True
        completed = turn.object("completed")
        self.history.append(turn.thread_id, completed)
        self._notify(
            "thread/status/changed", {"threadId": turn.thread_id, "status": {"type": "idle"}}
        )
        self._notify(
            "turn/completed", {"threadId": turn.thread_id, "turn": completed}
        )
        return self._retire(turn)

    def _fail(self, turn: Turn, message: str) -> Worker | None:
        if turn.terminal:
            return None
        turn.terminal = True
        error = {"message": message[:4096], "additionalDetails": None, "codexErrorInfo": "other"}
        completed = turn.object("failed", error)
        self.history.append(turn.thread_id, completed)
        self._notify(
            "thread/status/changed", {"threadId": turn.thread_id, "status": {"type": "systemError"}}
        )
        self._notify(
            "error",
            {
                "threadId": turn.thread_id,
                "turnId": turn.turn_id,
                "willRetry": False,
                "error": error,
            },
        )
        self._notify(
            "turn/completed", {"threadId": turn.thread_id, "turn": completed}
        )
        return self._retire(turn)

    def _finish_interrupted(self, turn: Turn) -> Worker | None:
        if turn.terminal:
            return None
        turn.terminal = True
        completed = turn.object("interrupted")
        self.history.append(turn.thread_id, completed)
        self._notify(
            "thread/status/changed", {"threadId": turn.thread_id, "status": {"type": "idle"}}
        )
        self._notify(
            "turn/completed", {"threadId": turn.thread_id, "turn": completed}
        )
        return self._retire(turn)

    def _retire(self, turn: Turn) -> Worker | None:
        with self._lock:
            active = self._active.pop(turn.thread_id, None)
            if active is None:
                return None
            stale = [
                request_id
                for request_id, pending in self._approvals.items()
                if pending.worker is active[1]
            ]
            for request_id in stale:
                self._approvals.pop(request_id, None)
            turns = self._turns.get(turn.thread_id, [])
            if turn in turns:
                turns.remove(turn)
            if not turns:
                self._turns.pop(turn.thread_id, None)
        return active[1]

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        self.parent.send({"method": method, "params": params})

    def _item(self, method: str, turn: Turn, item: dict[str, Any]) -> None:
        suffix = "startedAtMs" if method == "item/started" else "completedAtMs"
        self._notify(
            method,
            {
                "threadId": turn.thread_id,
                "turnId": turn.turn_id,
                "item": item,
                suffix: int(time.time() * 1000),
            },
        )


def _effort(params: dict[str, Any], fallback: str | None = None) -> str:
    value = params.get("effort")
    config = params.get("config")
    if value is None:
        value = config.get("model_reasoning_effort") if isinstance(config, dict) else None
    if value is None:
        collaboration = params.get("collaborationMode")
        settings = collaboration.get("settings") if isinstance(collaboration, dict) else None
        value = settings.get("reasoning_effort") if isinstance(settings, dict) else None
    effort = value if isinstance(value, str) else fallback or "medium"
    if effort not in EFFORTS:
        raise ClaudeError(f"unsupported Claude effort: {effort}")
    return effort


def _stable_id(*values: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, ":".join(values)))


def _worker_environment() -> dict[str, str]:
    allowed = {"HOME", "PATH", "SHELL", "TMPDIR", "USER", "LOGNAME", "LANG"}
    return {name: value for name, value in os.environ.items() if name in allowed}


def _provider_outcome(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.casefold()
    if "out of usage credits" in normalized or "usage credits" in normalized:
        return "credits"
    if any(
        marker in normalized
        for marker in (
            "rate limit",
            "rate_limit",
            "capacity limit",
            "usage limit",
            "limit reached",
            "too many requests",
            "subscription capacity",
            "account capacity",
            "http 429",
            "status 429",
        )
    ):
        return "rate_limit"
    if any(
        marker in normalized
        for marker in (
            "not entitled",
            "model unavailable",
            "model is unavailable",
            "not available for your account",
            "does not have access",
            "not enabled for your account",
        )
    ):
        return "unentitled"
    return None


def normalize_start(params: dict[str, Any]) -> str:
    model = params.get("model")
    if not isinstance(model, str):
        collaboration = params.get("collaborationMode")
        settings = collaboration.get("settings") if isinstance(collaboration, dict) else None
        model = settings.get("model") if isinstance(settings, dict) else None
    if model not in CLAUDE_MODELS:
        raise ClaudeError("unsupported Claude model")
    params["effort"] = _effort(params)
    params["modelProvider"] = PROVIDER
    params["historyMode"] = "legacy"
    return model
