from __future__ import annotations

import hashlib
import json
import os
import select
import subprocess
import time
from pathlib import Path
from typing import Any

from .paths import runtime_root
from .security import atomic_json, read_json, validate_private_file


class CapabilityError(RuntimeError):
    pass


PROBE_TIMEOUT_SECONDS = 15.0


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def receipt_path() -> Path:
    return runtime_root() / "codex-capability.json"


def probe(executable: str, *, codex_home: Path | None = None) -> dict[str, Any]:
    path = Path(executable).expanduser().resolve(strict=True)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise CapabilityError("Codex executable is unavailable")
    environment = None
    if codex_home is not None:
        resolved_home = codex_home.expanduser().resolve(strict=True)
        if not resolved_home.is_dir():
            raise CapabilityError("Codex probe home is unavailable")
        environment = os.environ.copy()
        environment["CODEX_HOME"] = str(resolved_home)
    process = subprocess.Popen(
        [str(path), "app-server", "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
        env=environment,
    )
    if process.stdin is None or process.stdout is None:
        raise CapabilityError("Codex app-server has no stdio")
    try:
        initialized = _request(
            process,
            1,
            "initialize",
            {
                "clientInfo": {"name": "codex-multiprovider-doctor", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
            PROBE_TIMEOUT_SECONDS,
        )
        process.stdin.write('{"method":"initialized"}\n')
        process.stdin.flush()
        models = _request(process, 2, "model/list", {"limit": 1}, PROBE_TIMEOUT_SECONDS)
    finally:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
    user_agent = initialized.get("userAgent")
    data = models.get("data")
    if not isinstance(user_agent, str) or not user_agent:
        raise CapabilityError("Codex initialize response has no user agent")
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        raise CapabilityError("Codex model/list response has an unsupported shape")
    required = {"model", "displayName", "supportedReasoningEfforts"}
    if not required.issubset(data[0]):
        raise CapabilityError("Codex model catalog lacks required fields")
    receipt = {
        "schema": 1,
        "executable_sha256": sha256_file(path),
        "user_agent": user_agent,
        "protocol": "stdio-jsonl-v2",
    }
    atomic_json(receipt_path(), receipt)
    return receipt


def verified(executable: str) -> bool:
    try:
        path = Path(executable).expanduser().resolve(strict=True)
        receipt = read_json(validate_private_file(receipt_path()))
        return (
            receipt.get("schema") == 1
            and receipt.get("protocol") == "stdio-jsonl-v2"
            and receipt.get("executable_sha256") == sha256_file(path)
        )
    except (OSError, CapabilityError, ValueError):
        return False


def _request(
    process: subprocess.Popen[str],
    request_id: int,
    method: str,
    params: object,
    timeout: float,
) -> dict[str, Any]:
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(
        json.dumps({"id": request_id, "method": method, "params": params}, separators=(",", ":"))
        + "\n"
    )
    process.stdin.flush()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ready, _, _ = select.select(
            [process.stdout.fileno()], [], [], max(0.0, deadline - time.monotonic())
        )
        if not ready:
            break
        line = process.stdout.readline()
        if not line:
            break
        value = json.loads(line)
        if not isinstance(value, dict) or value.get("id") != request_id:
            continue
        if "error" in value:
            raise CapabilityError(f"Codex {method} request failed")
        result = value.get("result")
        if not isinstance(result, dict):
            raise CapabilityError(f"Codex {method} response is invalid")
        return result
    raise CapabilityError(f"Codex {method} request timed out")
