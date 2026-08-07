from __future__ import annotations

import json
import re
import threading
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .paths import state_root
from .security import atomic_json

_SAFE_METHOD = re.compile(r"^[A-Za-z0-9_./:-]{1,128}$")


class TransportTrace:
    """Keep a bounded, payload-free JSON-RPC envelope trace for fatal exits."""

    def __init__(self, *, path: Path | None = None, limit: int = 64) -> None:
        self.path = path or state_root() / "diagnostics" / "desktop-transport-last.json"
        self._events: deque[dict[str, Any]] = deque(maxlen=limit)
        self._pending: dict[str, str] = {}
        self._pending_limit = max(limit * 4, 64)
        self._sequence = 0
        self._lock = threading.Lock()

    def record_raw(self, direction: str, raw: bytes) -> None:
        try:
            message = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if isinstance(message, dict):
            self.record(direction, message)

    def record(self, direction: str, message: dict[str, Any]) -> None:
        if direction not in {"desktop-to-mux", "mux-to-desktop"}:
            return
        method = _method(message.get("method"))
        request_id = message.get("id")
        with self._lock:
            kind = "message"
            if method is not None:
                kind = "request" if "id" in message else "notification"
                if kind == "request":
                    key = _request_key(request_id)
                    if key is not None:
                        self._pending[key] = method
                        while len(self._pending) > self._pending_limit:
                            self._pending.pop(next(iter(self._pending)))
            elif "id" in message and ("result" in message or "error" in message):
                kind = "error" if "error" in message else "response"
                key = _request_key(request_id)
                if key is not None:
                    method = self._pending.pop(key, None)
            self._sequence += 1
            self._events.append(
                {
                    "seq": self._sequence,
                    "direction": direction,
                    "kind": kind,
                    "method": method,
                }
            )

    def persist(self, reason: str, *, core_returncode: int | None = None) -> None:
        with self._lock:
            events = list(self._events)
        atomic_json(
            self.path,
            {
                "schema": 1,
                "observedAt": datetime.now(UTC).isoformat(),
                "reason": _reason(reason),
                "coreReturncode": core_returncode,
                "events": events,
            },
        )


def _method(value: object) -> str | None:
    return value if isinstance(value, str) and _SAFE_METHOD.fullmatch(value) else None


def _reason(value: str) -> str:
    return value if _SAFE_METHOD.fullmatch(value) else "unclassified"


def _request_key(value: object) -> str | None:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return None
