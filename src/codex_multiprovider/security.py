from __future__ import annotations

import json
import os
import stat
import tempfile
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any


class SecurityError(RuntimeError):
    pass


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def ensure_private_directory(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    info = path.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise SecurityError(f"unsafe private directory: {path}")
    return path


def validate_private_file(path: Path) -> Path:
    resolved = path.expanduser().resolve(strict=True)
    info = resolved.stat()
    if not stat.S_ISREG(info.st_mode):
        raise SecurityError(f"not a regular file: {resolved}")
    if info.st_uid != os.getuid():
        raise SecurityError(f"file is not owned by the current user: {resolved}")
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise SecurityError(f"file is accessible by another user: {resolved}")
    return resolved


def atomic_write(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    ensure_private_directory(path.parent)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temporary)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        with suppress(FileNotFoundError):
            temp_path.unlink()


def atomic_json(path: Path, value: Mapping[str, Any]) -> None:
    atomic_write(path, canonical_json(value) + b"\n")


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise SecurityError(f"expected JSON object: {path}")
    return value
