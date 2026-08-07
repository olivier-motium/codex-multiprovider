from __future__ import annotations

import json

from codex_multiprovider.transport_trace import TransportTrace


def test_transport_trace_is_bounded_and_never_persists_payloads_or_ids(tmp_path) -> None:
    path = tmp_path / "diagnostics" / "last.json"
    trace = TransportTrace(path=path, limit=3)
    trace.record(
        "desktop-to-mux",
        {
            "id": "private-thread-id",
            "method": "turn/start",
            "params": {"prompt": "private prompt", "token": "secret"},
        },
    )
    trace.record(
        "mux-to-desktop",
        {"id": "private-thread-id", "result": {"message": "private output"}},
    )
    trace.record("desktop-to-mux", {"method": "thread/started", "params": {"id": "secret"}})
    trace.record("desktop-to-mux", {"method": "unsafe method with payload"})

    trace.persist("core-eof", core_returncode=0)

    raw = path.read_text(encoding="utf-8")
    report = json.loads(raw)
    assert report["reason"] == "core-eof"
    assert report["coreReturncode"] == 0
    assert len(report["events"]) == 3
    assert report["events"][0]["method"] == "turn/start"
    assert report["events"][1]["method"] == "thread/started"
    assert report["events"][2]["method"] is None
    assert "private" not in raw
    assert "secret" not in raw
    assert path.stat().st_mode & 0o077 == 0
