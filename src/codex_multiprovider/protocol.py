from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from typing import Any, BinaryIO

MAX_FRAME_BYTES = 4 * 1024 * 1024


class ProtocolError(RuntimeError):
    pass


def decode_frame(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_FRAME_BYTES:
        raise ProtocolError("JSON-RPC frame exceeds 4 MiB")
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProtocolError("invalid JSON-RPC frame") from error
    if not isinstance(value, dict):
        raise ProtocolError("JSON-RPC frame is not an object")
    return value


def encode_frame(value: dict[str, Any]) -> bytes:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_FRAME_BYTES:
        raise ProtocolError("JSON-RPC frame exceeds 4 MiB")
    return raw + b"\n"


class LockedWriter:
    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream
        self._lock = threading.Lock()

    def send(self, value: dict[str, Any]) -> None:
        raw = encode_frame(value)
        with self._lock:
            self._stream.write(raw)
            self._stream.flush()

    def raw(self, value: bytes) -> None:
        if len(value) > MAX_FRAME_BYTES + 1:
            raise ProtocolError("raw JSON-RPC frame exceeds 4 MiB")
        with self._lock:
            self._stream.write(value if value.endswith(b"\n") else value + b"\n")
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
