from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, BinaryIO


class ProtocolError(RuntimeError):
    pass


def decode_frame(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProtocolError("invalid JSON-RPC frame") from error
    if not isinstance(value, dict):
        raise ProtocolError("JSON-RPC frame is not an object")
    return value


def encode_frame(value: dict[str, Any]) -> bytes:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return raw + b"\n"


class LockedWriter:
    def __init__(self, stream: BinaryIO, observer: Callable[[bytes], None] | None = None) -> None:
        self._stream = stream
        self._observer = observer
        self._lock = threading.Lock()

    def send(self, value: dict[str, Any]) -> None:
        raw = encode_frame(value)
        with self._lock:
            if self._observer is not None:
                self._observer(raw)
            self._stream.write(raw)
            self._stream.flush()

    def raw(self, value: bytes) -> None:
        with self._lock:
            raw = value if value.endswith(b"\n") else value + b"\n"
            if self._observer is not None:
                self._observer(raw)
            self._stream.write(raw)
            self._stream.flush()


@dataclass(frozen=True)
class PendingRequest:
    method: str
    metadata: dict[str, Any]


class RequestLedger:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, PendingRequest] = {}

    @staticmethod
    def key(request_id: object) -> str:
        return json.dumps(request_id, sort_keys=True, separators=(",", ":"))

    def put(self, request_id: object, method: str, **metadata: Any) -> None:
        with self._lock:
            self._pending[self.key(request_id)] = PendingRequest(method, metadata)

    def pop(self, request_id: object) -> PendingRequest | None:
        with self._lock:
            return self._pending.pop(self.key(request_id), None)
