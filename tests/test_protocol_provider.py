from __future__ import annotations

import io
import json

import pytest

from codex_multiprovider.catalog import (
    CLAUDE_MODELS,
    DEEPSEEK_MODEL,
    KIMI_MODEL,
    picker_model,
    project_catalog,
)
from codex_multiprovider.protocol import (
    MAX_FRAME_BYTES,
    LockedWriter,
    ProtocolError,
    RequestLedger,
    decode_frame,
    encode_frame,
)
from codex_multiprovider.providers.kimi import (
    CONTEXT_WINDOW,
    OpenRouterRuntime,
    codex_overrides,
    normalize_bound_turn,
    normalize_start,
    selected_model,
)


def test_protocol_round_trip_and_writer() -> None:
    value = {"id": 7, "params": {"message": "héllo"}}
    raw = encode_frame(value)
    assert raw.endswith(b"\n")
    assert decode_frame(raw) == value
    stream = io.BytesIO()
    writer = LockedWriter(stream)
    writer.send(value)
    writer.raw(b'{"method":"ready"}')
    assert stream.getvalue().splitlines() == [raw.rstrip(), b'{"method":"ready"}']


@pytest.mark.parametrize("raw", [b"[]\n", b"not json\n", b"null\n"])
def test_protocol_rejects_non_object_frames(raw: bytes) -> None:
    with pytest.raises(ProtocolError):
        decode_frame(raw)


def test_protocol_rejects_oversize_frames() -> None:
    with pytest.raises(ProtocolError, match="4 MiB"):
        decode_frame(b"x" * (MAX_FRAME_BYTES + 1))
    with pytest.raises(ProtocolError, match="4 MiB"):
        encode_frame({"value": "x" * MAX_FRAME_BYTES})


def test_request_ledger_distinguishes_json_rpc_id_types() -> None:
    ledger = RequestLedger()
    ledger.put(1, "numeric")
    ledger.put("1", "string")
    assert ledger.pop(1).method == "numeric"  # type: ignore[union-attr]
    assert ledger.pop("1").method == "string"  # type: ignore[union-attr]
    assert ledger.pop("missing") is None


def test_catalog_adds_only_missing_virtual_models() -> None:
    result = {"data": [picker_model(KIMI_MODEL)]}
    models_to_add = (KIMI_MODEL, DEEPSEEK_MODEL, *CLAUDE_MODELS)
    assert project_catalog(result, models_to_add) is True
    models = [item["model"] for item in result["data"]]
    assert models.count(KIMI_MODEL) == 1
    assert set(models) == {KIMI_MODEL, DEEPSEEK_MODEL, *CLAUDE_MODELS}
    assert project_catalog(result, models_to_add) is False
    assert picker_model(KIMI_MODEL)["contextWindow"] == CONTEXT_WINDOW
    deepseek = picker_model(DEEPSEEK_MODEL)
    assert deepseek["contextWindow"] == CONTEXT_WINDOW
    assert [item["reasoningEffort"] for item in deepseek["supportedReasoningEfforts"]] == [
        "high",
        "max",
    ]
    assert deepseek["inputModalities"] == ["text"]


def test_catalog_accepts_an_empty_ready_set() -> None:
    result: dict[str, object] = {"data": []}
    assert project_catalog(result, ()) is False
    assert result["data"] == []


def test_kimi_normalizes_start_and_bound_turn() -> None:
    params = {"model": KIMI_MODEL, "config": {"model_reasoning_effort": "invalid"}}
    normalize_start(params)
    assert params["modelProvider"] == "openrouter"
    assert params["config"] == {
        "model_context_window": CONTEXT_WINDOW,
        "model_reasoning_effort": "max",
    }
    bound = {
        "model": "wrong",
        "collaborationMode": {"settings": {"model": "wrong"}},
        "config": {},
    }
    normalize_bound_turn(bound)
    assert selected_model(bound) == KIMI_MODEL
    assert bound["collaborationMode"]["settings"]["model"] == KIMI_MODEL
    assert bound["modelProvider"] == "openrouter"


def test_deepseek_normalizes_start_and_bound_turn() -> None:
    params = {"model": DEEPSEEK_MODEL, "config": {"model_reasoning_effort": "xhigh"}}
    normalize_start(params, DEEPSEEK_MODEL)
    assert params["modelProvider"] == "openrouter"
    assert params["config"] == {
        "model_context_window": CONTEXT_WINDOW,
        "model_reasoning_effort": "max",
    }
    bound = {
        "model": KIMI_MODEL,
        "collaborationMode": {"settings": {"model": KIMI_MODEL}},
        "config": {"model_reasoning_effort": "high"},
    }
    normalize_bound_turn(bound, DEEPSEEK_MODEL)
    assert selected_model(bound) == DEEPSEEK_MODEL
    assert bound["collaborationMode"]["settings"]["model"] == DEEPSEEK_MODEL
    assert bound["modelProvider"] == "openrouter"


def test_openrouter_credential_and_core_auth_configuration_are_separate() -> None:
    runtime = OpenRouterRuntime("https://openrouter.ai/api/v1", "/usr/bin/printf synthetic-secret")
    assert runtime.credential() == "synthetic-secret"
    overrides = codex_overrides("https://openrouter.ai/api/v1", "/synthetic/openrouter-auth")
    assert "synthetic-secret" not in json.dumps(overrides)
    assert 'model_providers.openrouter.auth.command="/synthetic/openrouter-auth"' in overrides
    assert 'model_providers.openrouter.auth.args=["get"]' in overrides
    assert not any("env_key" in value for value in overrides)
    assert 'model_providers.openrouter.wire_api="responses"' in overrides
    assert 'model_providers.claude-code-local.wire_api="responses"' in overrides
