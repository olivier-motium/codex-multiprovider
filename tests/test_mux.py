from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
from typing import Any

import pytest

from codex_multiprovider import mux as mux_module
from codex_multiprovider.catalog import CLAUDE_MODELS, DEEPSEEK_MODEL, KIMI_MODEL
from codex_multiprovider.config import Config
from codex_multiprovider.mux import Mux
from codex_multiprovider.protocol import RequestLedger, encode_frame
from codex_multiprovider.security import SecurityError


class Capture:
    def __init__(self) -> None:
        self.values: list[dict[str, Any]] = []
        self.raw_values: list[bytes] = []

    def send(self, value: dict[str, Any]) -> None:
        self.values.append(json.loads(json.dumps(value)))

    def raw(self, value: bytes) -> None:
        self.raw_values.append(value)


class ProjectingClaude:
    def __init__(self) -> None:
        self.projected: list[str] = []
        self.bound: list[tuple[str, str, str, str | None]] = []
        self.steered: list[dict[str, Any]] = []

    def is_thread(self, thread_id: object) -> bool:
        return isinstance(thread_id, str) and thread_id.startswith("claude-")

    def handle_ui_response(self, _message: dict[str, Any]) -> bool:
        return False

    def supports(self, model: str) -> bool:
        return model in CLAUDE_MODELS

    def bind_core_thread(
        self, thread: dict[str, Any], model: str, cwd: str, effort: str | None = None
    ) -> None:
        self.bound.append((thread["id"], model, cwd, effort))

    def steer(self, request_id: object, params: dict[str, Any]) -> dict[str, Any]:
        self.steered.append(params)
        return {"id": request_id, "result": {"turnId": params["expectedTurnId"]}}

    def project_core_thread(self, thread: dict[str, Any]) -> bool:
        self.projected.append(thread["id"])
        thread["modelProvider"] = "claude-code-local"
        return True


class BrokenProjectingClaude(ProjectingClaude):
    def project_core_thread(self, thread: dict[str, Any]) -> bool:
        raise SecurityError(f"synthetic projection failure for {thread['id']}")


def _mux(*, verified: bool = True, api_key: str | None = "synthetic-api-key") -> Mux:
    mux = Mux.__new__(Mux)
    mux.config = Config(real_codex="/bin/true", openrouter_api_key=api_key)
    mux.ledger = RequestLedger()
    mux.thread_providers = {}
    mux.thread_models = {}
    mux.baseline_model = "gpt-stock"
    mux.baseline_effort = "high"
    mux.virtual_model = None
    mux.virtual_effort = None
    mux.protocol_verified = verified
    mux.parent = Capture()
    mux.core = Capture()
    mux.claude = ProjectingClaude()
    mux._kimi_ready = lambda: api_key is not None
    return mux


def test_thread_list_and_search_process_every_restored_thread() -> None:
    mux = _mux()
    mux.ledger.put("list", "thread/list")
    message = {
        "id": "list",
        "result": {"data": [{"id": "claude-one"}, {"id": "claude-two"}]},
    }
    assert mux._child_message(message) is True
    assert mux.claude.projected == ["claude-one", "claude-two"]
    mux.ledger.put("search", "thread/search")
    search = {
        "id": "search",
        "result": {"data": [{"thread": {"id": "claude-three"}}, {"thread": {"id": "claude-four"}}]},
    }
    assert mux._child_message(search) is True
    assert mux.claude.projected[-2:] == ["claude-three", "claude-four"]


def test_catalog_projection_is_gated_by_exact_executable_receipt() -> None:
    mux = _mux(verified=True)
    mux.ledger.put("models", "model/list")
    response = {
        "id": "models",
        "result": {
            "data": [
                {
                    "model": KIMI_MODEL,
                    "displayName": "Kimi placeholder",
                    "hidden": True,
                    "nativeField": "preserved",
                },
                *(
                    {
                        "model": model,
                        "displayName": "Claude placeholder",
                        "hidden": True,
                    }
                    for model in CLAUDE_MODELS
                ),
            ]
        },
    }
    assert mux._child_message(response) is True
    projected = {item["model"]: item for item in response["result"]["data"]}
    models = set(projected)
    assert models == {KIMI_MODEL, DEEPSEEK_MODEL, *CLAUDE_MODELS}
    assert all(projected[model]["hidden"] is False for model in models)
    assert projected[KIMI_MODEL]["displayName"] == "Kimi K3 (OpenRouter)"
    assert projected[KIMI_MODEL]["nativeField"] == "preserved"
    blocked = _mux(verified=False)
    blocked.ledger.put("models", "model/list")
    untouched = {"id": "models", "result": {"data": []}}
    assert blocked._child_message(untouched) is False
    assert untouched["result"]["data"] == []


def test_catalog_projects_no_virtual_rows_when_no_provider_is_ready() -> None:
    mux = _mux(api_key=None)
    mux.claude = None
    mux.ledger.put("models", "model/list")
    response = {"id": "models", "result": {"data": []}}
    assert mux._child_message(response) is False
    assert response["result"]["data"] == []


def test_catalog_latches_a_receipt_repaired_after_mux_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mux = _mux(verified=False)
    monkeypatch.setattr(mux_module, "verified", lambda _executable: True)
    mux.ledger.put("models", "model/list")
    response = {"id": "models", "result": {"data": []}}
    assert mux._child_message(response) is True
    assert mux.protocol_verified is True
    assert {row["model"] for row in response["result"]["data"]} == {
        KIMI_MODEL,
        DEEPSEEK_MODEL,
        *CLAUDE_MODELS,
    }


@pytest.mark.parametrize("model", (KIMI_MODEL, DEEPSEEK_MODEL))
def test_openrouter_model_start_and_bound_turn(model: str) -> None:
    mux = _mux()
    thread_id = f"{model}-thread"
    start = {
        "id": "start",
        "method": "thread/start",
        "params": {
            "model": model,
            "config": {
                "model_reasoning_effort": "xhigh"
                if model == DEEPSEEK_MODEL
                else "invalid"
            },
        },
    }
    mux._parent_frame(encode_frame(start))
    assert mux.core.values[-1]["params"]["modelProvider"] == "openrouter"
    mux._child_message(
        {
            "id": "start",
            "result": {
                "thread": {
                    "id": thread_id,
                    "model": model,
                    "modelProvider": "openrouter",
                }
            },
        }
    )
    assert mux.thread_providers[thread_id] == "openrouter"
    assert mux.thread_models[thread_id] == model
    mux._record_notification_owner(
        {
            "method": "thread/started",
            "params": {"thread": {"id": thread_id, "modelProvider": "openrouter"}},
        }
    )
    assert mux.thread_models[thread_id] == model

    turn = {
        "id": "turn",
        "method": "turn/start",
        "params": {
            "threadId": thread_id,
            "config": {"model_reasoning_effort": "xhigh"},
            "collaborationMode": {"settings": {"model": "wrong"}},
        },
    }
    mux._parent_frame(encode_frame(turn))
    forwarded = mux.core.values[-1]["params"]
    assert forwarded["model"] == model
    assert forwarded["modelProvider"] == "openrouter"
    assert forwarded["config"]["model_context_window"] == 1_048_576
    assert forwarded["config"]["model_reasoning_effort"] == "max"
    assert forwarded["collaborationMode"]["settings"]["model"] == model

    other_model = DEEPSEEK_MODEL if model == KIMI_MODEL else KIMI_MODEL
    before = len(mux.core.values)
    mux._parent_frame(
        encode_frame(
            {
                "id": "switch",
                "method": "thread/settings/update",
                "params": {
                    "threadId": thread_id,
                    "collaborationMode": {"settings": {"model": other_model}},
                },
            }
        )
    )
    assert len(mux.core.values) == before
    assert "cannot switch models or providers" in mux.parent.values[-1]["error"]["message"]


def test_core_projection_failure_is_reported_without_stopping_forwarding(
    capsys: Any,
) -> None:
    mux = _mux()
    mux.claude = BrokenProjectingClaude()
    mux.ledger.put("list", "thread/list")
    mux._child_frame(
        encode_frame({"id": "list", "result": {"data": [{"id": "claude-one"}]}})
    )
    error = mux.parent.values[-1]
    assert error["id"] == "list"
    assert "failed closed" in error["error"]["message"]
    assert mux.parent.raw_values == []
    assert "core response projection failed" in capsys.readouterr().err


def test_thread_start_projection_failure_rolls_back_provider_ownership() -> None:
    mux = _mux()
    mux.claude = BrokenProjectingClaude()
    mux.ledger.put(
        "start",
        "thread/start",
        provider="claude-code-local",
        model="claude-sonnet-5",
        cwd="/tmp",
    )
    message = {"id": "start", "result": {"thread": {"id": "claude-new"}}}
    with pytest.raises(SecurityError, match="synthetic projection failure"):
        mux._child_message(message)
    assert "claude-new" not in mux.thread_providers


def test_claude_thread_start_binds_selected_effort() -> None:
    mux = _mux()
    start = {
        "id": "start",
        "method": "thread/start",
        "params": {
            "model": "claude-opus-5",
            "cwd": "/tmp",
            "collaborationMode": {
                "settings": {"model": "claude-opus-5", "reasoning_effort": "xhigh"}
            },
        },
    }

    mux._parent_frame(encode_frame(start))
    assert mux.core.values[-1]["params"]["effort"] == "xhigh"
    mux._child_message({"id": "start", "result": {"thread": {"id": "claude-new"}}})

    assert mux.claude.bound == [("claude-new", "claude-opus-5", "/tmp", "xhigh")]


def test_claude_steer_is_answered_locally_instead_of_by_the_signed_core() -> None:
    mux = _mux()
    steer = {
        "id": "steer",
        "method": "turn/steer",
        "params": {
            "threadId": "claude-bound",
            "expectedTurnId": "turn-1",
            "input": [{"type": "text", "text": "also check the tests"}],
        },
    }

    mux._parent_frame(encode_frame(steer))

    assert mux.core.values == []
    assert mux.claude.steered == [steer["params"]]
    assert mux.parent.values[-1] == {"id": "steer", "result": {"turnId": "turn-1"}}


def test_virtual_config_is_runtime_only_and_preserves_stock_config() -> None:
    mux = _mux()
    message = {
        "id": "write",
        "method": "config/batchWrite",
        "params": {
            "edits": [
                {"keyPath": "model", "value": KIMI_MODEL},
                {"keyPath": "model_reasoning_effort", "value": "max"},
            ]
        },
    }
    assert mux._virtual_config_write(message) is None
    assert message["params"]["edits"] == [
        {"keyPath": "model", "value": "gpt-stock"},
        {"keyPath": "model_reasoning_effort", "value": "high"},
    ]
    response = {"id": "write", "result": {"status": "ok"}}
    assert mux._child_message(response) is False
    assert mux.virtual_model == KIMI_MODEL
    assert mux.virtual_effort == "max"


def test_virtual_provider_fails_closed_without_protocol_receipt() -> None:
    mux = _mux(verified=False)
    mux._parent_frame(
        encode_frame({"id": "start", "method": "thread/start", "params": {"model": KIMI_MODEL}})
    )
    assert mux.core.values == []
    assert "doctor validates" in mux.parent.values[-1]["error"]["message"]


def test_kimi_fails_closed_without_api_key() -> None:
    mux = _mux(verified=True, api_key=None)
    mux._parent_frame(
        encode_frame({"id": "start", "method": "thread/start", "params": {"model": KIMI_MODEL}})
    )
    assert mux.core.values == []
    assert "API key" in mux.parent.values[-1]["error"]["message"]


def test_bound_claude_turn_fails_cleanly_when_runtime_is_unavailable() -> None:
    mux = _mux()
    mux.claude = None
    mux.thread_providers["claude-bound"] = "claude-code-local"
    mux._parent_frame(
        encode_frame(
            {
                "id": "turn",
                "method": "turn/start",
                "params": {"threadId": "claude-bound", "input": [{"type": "text", "text": "x"}]},
            }
        )
    )
    assert mux.core.values == []
    assert "Claude is unavailable" in mux.parent.values[-1]["error"]["message"]


def test_new_work_fails_closed_after_an_in_place_desktop_update(tmp_path) -> None:
    mux = _mux()
    bundle = tmp_path / "ChatGPT.app"
    bundle.mkdir()
    mux._desktop_bundle = bundle
    mux._desktop_bundle_mtime_ns = bundle.stat().st_mtime_ns
    bundle.touch()
    os.utime(bundle, ns=(mux._desktop_bundle_mtime_ns + 1, mux._desktop_bundle_mtime_ns + 1))

    mux._parent_frame(
        encode_frame(
            {
                "id": "start",
                "method": "turn/start",
                "params": {"threadId": "claude-bound"},
            }
        )
    )

    assert mux.core.values == []
    assert "updated while this process was running" in mux.parent.values[-1]["error"]["message"]
    assert mux._shutdown_reason == "desktop-bundle-changed"


def test_stop_core_reaps_a_child_that_ignores_stdin() -> None:
    mux = Mux.__new__(Mux)
    mux.child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        start_new_session=True,
    )

    mux._stop_core()

    assert mux.child.poll() is not None
    try:
        os.killpg(mux.child.pid, signal.SIGCONT)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError("core process group survived mux shutdown")


def test_unexpected_core_eof_forces_the_wrapper_to_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Core:
        stdout = io.BytesIO()
        returncode = 0

        @staticmethod
        def poll() -> int:
            return 0

    class Claude:
        aborted = False

        def abort(self) -> None:
            self.aborted = True

    class WrapperExit(RuntimeError):
        pass

    mux = Mux.__new__(Mux)
    mux.child = Core()  # type: ignore[assignment]
    mux.claude = Claude()  # type: ignore[assignment]
    mux._stopping = False
    mux._shutdown_reason = "parent-eof"
    persisted: list[str] = []
    monkeypatch.setattr(mux, "_persist_transport_trace", lambda: persisted.append("saved"))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(WrapperExit(code)))

    with pytest.raises(WrapperExit, match="2"):
        mux._child_loop()

    assert mux._shutdown_reason == "core-eof"
    assert mux.claude.aborted is True
    assert persisted == ["saved"]


def test_reload_signals_do_not_terminate_the_desktop_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mux = Mux.__new__(Mux)
    handlers: list[tuple[int, object]] = []
    monkeypatch.setattr(
        signal,
        "signal",
        lambda signum, handler: handlers.append((signum, handler)),
    )

    previous = mux._install_signal_handlers()

    assert set(previous) == {signal.SIGTERM, signal.SIGHUP}
    assert handlers == [
        (signal.SIGTERM, mux._graceful_exit_on_signal),
        (signal.SIGHUP, mux._graceful_exit_on_signal),
    ]
    with pytest.raises(SystemExit) as exit_info:
        mux._graceful_exit_on_signal(signal.SIGTERM, None)
    assert exit_info.value.code == 0
