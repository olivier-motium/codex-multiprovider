from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any

from .capability import verified
from .catalog import CLAUDE_MODELS, OPENROUTER_MODELS, project_catalog
from .config import Config
from .paths import runtime_root
from .protocol import LockedWriter, ProtocolError, RequestLedger, decode_frame
from .providers import kimi
from .providers.claude import PROVIDER as CLAUDE_PROVIDER
from .providers.claude import ClaudeError, ClaudeRuntime, normalize_start
from .providers.claude_route import AIAccountsClaudeRoute, ClaudeRouteError
from .security import SecurityError
from .transport_trace import TransportTrace

OPENAI_PROVIDER = "openai"
VIRTUAL_MODELS = {*OPENROUTER_MODELS, *CLAUDE_MODELS}


class MuxError(RuntimeError):
    pass


class Mux:
    def __init__(self, config: Config, argv: list[str]) -> None:
        if not config.real_codex:
            raise MuxError("real Codex executable is not configured")
        self.config = config
        self.ledger = RequestLedger()
        self.thread_providers: dict[str, str] = {}
        self.thread_models: dict[str, str] = {}
        self.baseline_model: str | None = None
        self.baseline_effort: object = None
        self.virtual_model: str | None = None
        self.virtual_effort: str | None = None
        self.transport_trace = TransportTrace()
        self._shutdown_reason = "parent-eof"
        self._stopping = False
        self._desktop_bundle = _desktop_app_bundle(config.real_codex)
        self._desktop_bundle_mtime_ns = _mtime_ns(self._desktop_bundle)
        self.protocol_verified = verified(config.real_codex)
        overrides = _provider_overrides(config)
        command = [config.real_codex, *overrides, *argv]
        self.child = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            start_new_session=True,
        )
        if self.child.stdin is None or self.child.stdout is None:
            raise MuxError("real Codex app-server did not expose stdio")
        self.core = LockedWriter(self.child.stdin)
        self.parent = LockedWriter(
            sys.stdout.buffer,
            observer=lambda raw: self.transport_trace.record_raw("mux-to-desktop", raw),
        )
        self.claude = self._claude_runtime()

    def _claude_runtime(self) -> ClaudeRuntime | None:
        route: AIAccountsClaudeRoute | None = None
        route_command = os.environ.get("CODEX_MULTIPROVIDER_AI_ACCOUNT") or shutil.which(
            "ai-account"
        )
        if route_command:
            try:
                route = AIAccountsClaudeRoute.discover()
            except (ClaudeRouteError, OSError):
                # Never silently downgrade a managed installation to the
                # ambient Claude profile when its account route fails closed.
                return None
        if route is None and (not self.config.claude_cli or not self.config.claude_config_dir):
            return None
        script = runtime_root() / "worker" / "claude_worker.mjs"
        if not script.is_file():
            return None
        try:
            return ClaudeRuntime(
                claude_cli=self.config.claude_cli,
                claude_config_dir=self.config.claude_config_dir,
                worker_script=script,
                parent=self.parent,
                core=self.core,
                route=route,
            )
        except (OSError, ClaudeError):
            return None

    def _kimi_ready(self) -> bool:
        # OpenRouter models are servable when the ai-accounts managed block
        # owns the provider in the config the signed core reads.
        config_path = (
            Path(os.environ.get("CODEX_HOME", "") or Path.home() / ".codex").expanduser()
            / "config.toml"
        )
        try:
            return "[model_providers.openrouter]" in config_path.read_text(encoding="utf-8")
        except OSError:
            return False

    def run(self) -> int:
        child_reader = threading.Thread(
            target=self._child_loop,
            name="codex-core-reader",
            daemon=True,
        )
        previous_handlers = self._install_signal_handlers()
        child_reader.start()
        try:
            for raw in sys.stdin.buffer:
                self._parent_frame(raw)
        except BrokenPipeError:
            self._shutdown_reason = "broken-core-pipe"
        except ProtocolError:
            self._shutdown_reason = "invalid-parent-frame"
            print("codex-multiprovider: invalid client protocol frame", file=sys.stderr)
        finally:
            self._stopping = True
            if self.claude is not None:
                self.claude.close()
            self._stop_core()
            child_reader.join(timeout=2)
            self._restore_signal_handlers(previous_handlers)
            self._persist_transport_trace()
        return self.child.returncode if self.child.returncode is not None else 2

    def _install_signal_handlers(self) -> dict[signal.Signals, object]:
        if threading.current_thread() is not threading.main_thread():
            return {}
        previous: dict[signal.Signals, object] = {}
        for signum in (signal.SIGTERM, signal.SIGHUP):
            previous[signum] = signal.getsignal(signum)
            signal.signal(signum, self._graceful_exit_on_signal)
        return previous

    @staticmethod
    def _restore_signal_handlers(previous: dict[signal.Signals, object]) -> None:
        for signum, handler in previous.items():
            signal.signal(signum, handler)

    def _graceful_exit_on_signal(self, signum: int, _frame: object) -> None:
        """Let Desktop recycle the mux while still running bounded cleanup."""
        self._shutdown_reason = f"signal:{signal.Signals(signum).name}"
        raise SystemExit(0)

    def _persist_transport_trace(self) -> None:
        trace = getattr(self, "transport_trace", None)
        if trace is None:
            return
        with suppress(OSError, SecurityError, ValueError):
            trace.persist(
                self._shutdown_reason,
                core_returncode=self.child.returncode,
            )

    def _stop_core(self) -> None:
        with suppress(OSError):
            self.child.stdin.close()  # type: ignore[union-attr]
        if self.child.poll() is not None:
            return
        try:
            self.child.wait(timeout=1)
            return
        except subprocess.TimeoutExpired:
            pass
        self._signal_core(signal.SIGTERM)
        try:
            self.child.wait(timeout=1)
            return
        except subprocess.TimeoutExpired:
            pass
        self._signal_core(signal.SIGKILL)
        self.child.wait(timeout=2)

    def _signal_core(self, signum: signal.Signals) -> None:
        if self.child.poll() is not None:
            return
        with suppress(ProcessLookupError):
            os.killpg(self.child.pid, signum)

    def _parent_frame(self, raw: bytes) -> None:
        trace = getattr(self, "transport_trace", None)
        if trace is not None:
            trace.record_raw("desktop-to-mux", raw)
        message = decode_frame(raw)
        if self.claude and self.claude.handle_ui_response(message):
            return
        method = message.get("method")
        params = message.get("params")
        request_id = message.get("id")
        if not isinstance(method, str) or not isinstance(params, dict):
            self.core.raw(raw)
            return
        if method in {"thread/start", "turn/start"} and not self._desktop_bundle_unchanged():
            self._shutdown_reason = "desktop-bundle-changed"
            self.parent.send(
                _rpc_error(
                    request_id,
                    "ChatGPT/Codex updated while this process was running. Fully quit and "
                    "reopen the app before starting more work.",
                )
            )
            return
        thread_id = _thread_id(params)
        provider = self._provider(thread_id)
        if provider == CLAUDE_PROVIDER and self.claude is None and method == "turn/start":
            self.parent.send(
                _rpc_error(
                    request_id,
                    "Claude is unavailable until its CLI, profile, worker, and Node.js are ready.",
                )
            )
            return
        if self.claude and provider == CLAUDE_PROVIDER:
            if method == "turn/start":
                self.parent.send(
                    self._local(lambda: self.claude.start_turn(request_id, params), request_id)
                )
                return
            if method == "turn/interrupt":
                self.parent.send(
                    self._local(lambda: self.claude.interrupt(request_id, params), request_id)
                )
                return
            if method == "turn/steer":
                self.parent.send(
                    self._local(lambda: self.claude.steer(request_id, params), request_id)
                )
                return
            if method in {"thread/fork", "spawnAgent", "agent/spawn"}:
                self.parent.send(
                    _rpc_error(
                        request_id,
                        "Claude task forking is unavailable in this alpha; "
                        "no request was forwarded.",
                    )
                )
                return
        if provider == kimi.PROVIDER and method == "turn/start":
            model = self._binding_model(thread_id)
            if model not in OPENROUTER_MODELS:
                self.parent.send(
                    _rpc_error(
                        request_id,
                        "OpenRouter task binding is unavailable; restart after checking "
                        "the task model.",
                    )
                )
                return
            kimi.normalize_bound_turn(params, model)
        if provider in {kimi.PROVIDER, CLAUDE_PROVIDER} and method == "thread/settings/update":
            selected = kimi.selected_model(params)
            expected = self._binding_model(thread_id)
            if selected and selected != expected:
                self.parent.send(
                    _rpc_error(
                        request_id,
                        "A model-bound task cannot switch models or providers; start a new task.",
                    )
                )
                return
        if method == "thread/start":
            model = kimi.selected_model(params) or self.virtual_model
            if model in VIRTUAL_MODELS and not self.protocol_verified:
                self.parent.send(
                    _rpc_error(
                        request_id,
                        "Virtual providers are disabled until doctor validates "
                        "this exact Codex executable.",
                    )
                )
                return
            if model in OPENROUTER_MODELS:
                if not self._kimi_ready():
                    self.parent.send(
                        _rpc_error(
                            request_id,
                            "OpenRouter models are unavailable until an OpenRouter API key "
                            "is configured.",
                        )
                    )
                    return
                params.setdefault("model", model)
                kimi.normalize_start(params, model)
                self.ledger.put(
                    request_id,
                    method,
                    provider=kimi.PROVIDER,
                    model=model,
                    cwd=params.get("cwd"),
                )
            elif model in CLAUDE_MODELS:
                if self.claude is None or not self.claude.supports(model):
                    self.parent.send(
                        _rpc_error(
                            request_id,
                            "Claude is unavailable until its CLI, profile, worker, "
                            "and Node.js are ready.",
                        )
                    )
                    return
                params.setdefault("model", model)
                normalized = self._local(lambda: normalize_start(params), request_id)
                if isinstance(normalized, dict):
                    self.parent.send(normalized)
                    return
                self.ledger.put(
                    request_id,
                    method,
                    provider=CLAUDE_PROVIDER,
                    model=model,
                    cwd=params.get("cwd"),
                    effort=params.get("effort"),
                )
            else:
                self.ledger.put(request_id, method, provider=OPENAI_PROVIDER, model=model)
        elif method in {
            "thread/resume",
            "thread/read",
            "thread/list",
            "thread/search",
            "model/list",
            "config/read",
        }:
            self.ledger.put(request_id, method)
        elif method == "config/batchWrite":
            local = self._virtual_config_write(message)
            if local is not None:
                self.parent.send(local)
                return
        self.core.send(message)

    def _child_loop(self) -> None:
        assert self.child.stdout is not None
        try:
            for raw in self.child.stdout:
                self._child_frame(raw)
        except BrokenPipeError:
            self._shutdown_reason = "broken-parent-pipe"
            return
        except ProtocolError:
            self._shutdown_reason = "invalid-core-frame"
            print("codex-multiprovider: invalid core protocol frame", file=sys.stderr)
        else:
            if not self._stopping and self._shutdown_reason == "parent-eof":
                self._shutdown_reason = "core-eof"
                self._exit_after_core_eof()
            else:
                self._persist_transport_trace()

    def _exit_after_core_eof(self) -> None:
        """Never leave a wrapper alive after its signed core disappears."""
        try:
            if self.claude is not None:
                self.claude.abort()
        finally:
            self._persist_transport_trace()
            returncode = self.child.poll()
            os._exit(returncode if isinstance(returncode, int) and returncode != 0 else 2)

    def _child_frame(self, raw: bytes) -> None:
        message = decode_frame(raw)
        request_id = message.get("id")
        try:
            changed = self._child_message(message)
        except (ClaudeError, SecurityError, OSError, ValueError):
            print("codex-multiprovider: core response projection failed", file=sys.stderr)
            if "id" in message:
                self.parent.send(
                    _rpc_error(
                        request_id,
                        "Provider state projection failed closed; restart after checking doctor.",
                    )
                )
            return
        if changed:
            self.parent.send(message)
        else:
            self.parent.raw(raw)

    def _child_message(self, message: dict[str, Any]) -> bool:
        if "id" not in message:
            self._record_notification_owner(message)
            return False
        pending = self.ledger.pop(message.get("id"))
        if pending is None or "error" in message:
            return False
        result = message.get("result")
        if pending.method == "model/list":
            if not self.protocol_verified:
                self.protocol_verified = verified(self.config.real_codex)
                if not self.protocol_verified:
                    return False
            models: list[str] = []
            if self._kimi_ready():
                models.extend(OPENROUTER_MODELS)
            if self.claude is not None:
                models.extend(
                    model for model in CLAUDE_MODELS if self.claude.supports(model)
                )
            return project_catalog(result, tuple(models))
        if pending.method == "config/read":
            return self._project_config(result)
        if pending.method == "config/batchWrite":
            if isinstance(result, dict) and result.get("status") == "ok":
                self.virtual_model = pending.metadata.get("virtual_model")
                self.virtual_effort = pending.metadata.get("virtual_effort")
            return False
        if pending.method == "thread/start" and isinstance(result, dict):
            thread = result.get("thread")
            provider = pending.metadata.get("provider")
            if isinstance(thread, dict) and isinstance(thread.get("id"), str):
                thread_id = thread["id"]
                self.thread_providers[thread_id] = provider
                model = pending.metadata.get("model")
                if model not in VIRTUAL_MODELS:
                    model = result.get("model")
                if provider == kimi.PROVIDER and model in OPENROUTER_MODELS:
                    self.thread_models[thread_id] = model
                if provider == CLAUDE_PROVIDER and self.claude:
                    cwd = pending.metadata.get("cwd")
                    if isinstance(cwd, str) and isinstance(model, str):
                        try:
                            effort = pending.metadata.get("effort")
                            self.claude.bind_core_thread(
                                thread,
                                model,
                                cwd,
                                effort if isinstance(effort, str) else None,
                            )
                            return self.claude.project_core_thread(thread)
                        except (ClaudeError, SecurityError, OSError, ValueError):
                            self.thread_providers.pop(thread["id"], None)
                            raise
            return False
        if pending.method in {"thread/read", "thread/resume"} and isinstance(result, dict):
            return self._record_thread(result.get("thread"), result.get("model"))
        if pending.method == "thread/list" and isinstance(result, dict):
            data = result.get("data")
            if isinstance(data, list):
                changed = False
                for thread in data:
                    changed = self._record_thread(thread) or changed
                return changed
        if pending.method == "thread/search" and isinstance(result, dict):
            data = result.get("data")
            if isinstance(data, list):
                changed = False
                for item in data:
                    if isinstance(item, dict):
                        changed = self._record_thread(item.get("thread")) or changed
                return changed
        return False

    def _record_thread(self, thread: object, model_hint: object = None) -> bool:
        if not isinstance(thread, dict) or not isinstance(thread.get("id"), str):
            return False
        thread_id = thread["id"]
        provider = thread.get("modelProvider")
        model = thread.get("model")
        if not isinstance(model, str):
            model = model_hint
        if provider in {OPENAI_PROVIDER, kimi.PROVIDER, CLAUDE_PROVIDER}:
            self.thread_providers[thread_id] = provider
            if provider == kimi.PROVIDER:
                if model in OPENROUTER_MODELS:
                    self.thread_models[thread_id] = model
                elif isinstance(model, str):
                    self.thread_models.pop(thread_id, None)
        elif model in OPENROUTER_MODELS:
            self.thread_providers[thread_id] = kimi.PROVIDER
            self.thread_models[thread_id] = model
        elif model in CLAUDE_MODELS:
            self.thread_providers[thread_id] = CLAUDE_PROVIDER
        if self.claude and self.claude.is_thread(thread_id):
            self.thread_providers[thread_id] = CLAUDE_PROVIDER
            return self.claude.project_core_thread(thread)
        return False

    def _record_notification_owner(self, message: dict[str, Any]) -> None:
        params = message.get("params")
        if not isinstance(params, dict):
            return
        thread = params.get("thread")
        if isinstance(thread, dict):
            self._record_thread(thread)

    def _provider(self, thread_id: str | None) -> str | None:
        if not thread_id:
            return None
        if self.claude and self.claude.is_thread(thread_id):
            return CLAUDE_PROVIDER
        return self.thread_providers.get(thread_id)

    def _binding_model(self, thread_id: str | None) -> str | None:
        if not thread_id:
            return None
        if self.claude and self.claude.is_thread(thread_id):
            binding = self.claude.store.get(thread_id)
            return binding.model if binding else None
        return self.thread_models.get(thread_id)

    def _desktop_bundle_unchanged(self) -> bool:
        bundle = getattr(self, "_desktop_bundle", None)
        baseline = getattr(self, "_desktop_bundle_mtime_ns", None)
        if bundle is None:
            return True
        current = _mtime_ns(bundle)
        return current is not None and current == baseline

    def _project_config(self, result: object) -> bool:
        if not isinstance(result, dict) or not isinstance(result.get("config"), dict):
            return False
        config = result["config"]
        model = config.get("model")
        if isinstance(model, str) and model not in VIRTUAL_MODELS:
            self.baseline_model = model
            self.baseline_effort = config.get("model_reasoning_effort")
        if self.virtual_model not in VIRTUAL_MODELS:
            return False
        config["model"] = self.virtual_model
        config["model_reasoning_effort"] = self.virtual_effort or kimi.MODEL_DEFAULT_EFFORT.get(
            self.virtual_model, "medium"
        )
        return True

    def _virtual_config_write(self, message: dict[str, Any]) -> dict[str, Any] | None:
        params = message.get("params")
        edits = params.get("edits") if isinstance(params, dict) else None
        if not isinstance(edits, list):
            return None
        model_edit = next(
            (edit for edit in edits if isinstance(edit, dict) and edit.get("keyPath") == "model"),
            None,
        )
        if not isinstance(model_edit, dict) or model_edit.get("value") not in VIRTUAL_MODELS:
            self.ledger.put(message.get("id"), "config/batchWrite", clear_virtual=True)
            self.virtual_model = None
            self.virtual_effort = None
            return None
        allowed = {"model", "model_reasoning_effort"}
        if any(not isinstance(edit, dict) or edit.get("keyPath") not in allowed for edit in edits):
            return _rpc_error(
                message.get("id"),
                "Virtual provider selection cannot be mixed with unrelated configuration edits.",
            )
        if params.get("filePath") is not None:
            return _rpc_error(
                message.get("id"),
                "Virtual provider selection is runtime-only and was not persisted.",
            )
        if self.baseline_model is None:
            return _rpc_error(
                message.get("id"),
                "Read the active Codex configuration before selecting a virtual provider.",
            )
        virtual_model = model_edit["value"]
        effort_edit = next(
            (
                edit
                for edit in edits
                if isinstance(edit, dict) and edit.get("keyPath") == "model_reasoning_effort"
            ),
            None,
        )
        effort = effort_edit.get("value") if isinstance(effort_edit, dict) else None
        if virtual_model in kimi.OPENROUTER_MODELS:
            effort = kimi.normalized_effort(virtual_model, effort)
        model_edit["value"] = self.baseline_model
        if isinstance(effort_edit, dict):
            effort_edit["value"] = self.baseline_effort
        params["reloadUserConfig"] = False
        self.ledger.put(
            message.get("id"),
            "config/batchWrite",
            virtual_model=virtual_model,
            virtual_effort=effort,
        )
        return None

    @staticmethod
    def _local(call: Any, request_id: object) -> dict[str, Any]:
        try:
            return call()
        except (ClaudeError, OSError, ValueError) as error:
            return _rpc_error(request_id, str(error))

def _provider_overrides(config: Config) -> list[str]:
    del config
    return kimi.codex_overrides()


def _thread_id(params: dict[str, Any]) -> str | None:
    value = params.get("threadId")
    if not isinstance(value, str):
        value = params.get("parentThreadId")
    return value if isinstance(value, str) else None


def _rpc_error(request_id: object, message: str) -> dict[str, Any]:
    return {"id": request_id, "error": {"code": -32602, "message": message}}


def _desktop_app_bundle(real_codex: str) -> Path | None:
    path = Path(real_codex)
    return next(
        (
            Path(*path.parts[: index + 1])
            for index, part in enumerate(path.parts)
            if part in {"ChatGPT.app", "Codex.app"}
        ),
        None,
    )


def _mtime_ns(path: Path | None) -> int | None:
    if path is None:
        return None
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def run_mux(argv: list[str]) -> int:
    return Mux(Config.load(), argv).run()


def should_proxy(argv: list[str]) -> bool:
    return "app-server" in argv


def passthrough(argv: list[str]) -> int:
    config = Config.load()
    if not config.real_codex:
        raise MuxError("real Codex executable is not configured")
    return subprocess.call([config.real_codex, *argv])


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        return run_mux(arguments) if should_proxy(arguments) else passthrough(arguments)
    except (MuxError, OSError, SecurityError) as error:
        print(f"codex-multiprovider: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
