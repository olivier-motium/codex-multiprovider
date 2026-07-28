from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO

MODEL = "claude-fable-5"
EFFORT = "max"
MARKER = "FABLE_VERDICT:"
TOOLS = "Read,Glob,Grep"
MAX_NATIVE_SENTINEL = str(2**53 - 1)
SYSTEM_CONTRACT = (
    "Act as an independent senior reviewer. Prefer the smallest design that proves the requested "
    "outcome. Challenge speculative abstractions, compatibility with unreleased behavior, dormant "
    "flags, duplicated paths, and dead code. Ask what can be removed. A finding must be material; "
    "no material objection is an acceptable result. Complete the review rather than stopping at a "
    "plan. The final non-empty line must be `FABLE_VERDICT: <short verdict>` and must appear only "
    "after all reasoning and recommendations are complete."
)


class FableError(RuntimeError):
    pass


@dataclass(frozen=True)
class Outcome:
    text: str
    model: str
    effort: str
    session_id: str
    continuations: int

    def public(self) -> dict[str, object]:
        return {
            "complete": True,
            "model": self.model,
            "effort": self.effort,
            "session_id": self.session_id,
            "continuations": self.continuations,
            "persistence": "disabled",
            "text": self.text,
        }


def run(
    prompt: str,
    *,
    claude_cli: str,
    claude_config_dir: str,
    cwd: Path,
    timeout: float = 900,
) -> Outcome:
    if not prompt.strip():
        raise FableError("Fable prompt is empty")
    settings = json.dumps(
        {"env": {"CLAUDE_CODE_MAX_OUTPUT_TOKENS": MAX_NATIVE_SENTINEL}},
        separators=(",", ":"),
    )
    command = [
        str(Path(claude_cli).expanduser().resolve(strict=True)),
        "-p",
        "--model",
        MODEL,
        "--effort",
        EFFORT,
        "--permission-mode",
        "default",
        "--tools",
        TOOLS,
        "--disallowedTools",
        "Write,Edit,MultiEdit,Agent",
        "--append-system-prompt",
        SYSTEM_CONTRACT,
        "--settings",
        settings,
        "--no-session-persistence",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    environment = {
        name: value
        for name, value in os.environ.items()
        if name in {"HOME", "PATH", "SHELL", "TMPDIR", "USER", "LOGNAME", "LANG"}
    }
    environment["CLAUDE_CONFIG_DIR"] = str(
        Path(claude_config_dir).expanduser().resolve(strict=True)
    )
    environment["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = MAX_NATIVE_SENTINEL
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        start_new_session=True,
    )
    if process.stdin is None or process.stdout is None or process.stderr is None:
        raise FableError("Fable process did not expose stdio")
    events: queue.Queue[tuple[str, str | None]] = queue.Queue()
    for name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
        threading.Thread(
            target=_reader, args=(name, stream, events), name=f"fable-{name}", daemon=True
        ).start()

    def send(text: str) -> None:
        process.stdin.write(_user_message(text) + "\n")
        process.stdin.flush()

    session_id = ""
    texts: list[str] = []
    continuations = 0
    stderr_tail: list[str] = []
    streams = 2
    last_activity = time.monotonic()
    try:
        send(prompt)
        while True:
            remaining = timeout - (time.monotonic() - last_activity)
            if remaining <= 0:
                raise FableError("Fable produced no stream activity before timeout")
            try:
                source, raw = events.get(timeout=min(1.0, remaining))
            except queue.Empty:
                if process.poll() is not None and streams == 0:
                    raise FableError("Fable exited before a complete verdict") from None
                continue
            last_activity = time.monotonic()
            if raw is None:
                streams -= 1
                continue
            if source == "stderr":
                stderr_tail.append(raw.rstrip())
                stderr_tail = stderr_tail[-20:]
                continue
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "system" and event.get("subtype") == "init":
                if event.get("model") != MODEL:
                    raise FableError("Fable model identity mismatch")
                candidate = event.get("session_id")
                if not isinstance(candidate, str) or not candidate:
                    raise FableError("Fable init has no session id")
                if session_id and candidate != session_id:
                    raise FableError("Fable stream changed session id")
                session_id = candidate
                continue
            if event.get("type") != "result":
                continue
            candidate = event.get("session_id")
            if isinstance(candidate, str) and candidate:
                if session_id and candidate != session_id:
                    raise FableError("Fable result changed session id")
                session_id = candidate
            text = event.get("result")
            if event.get("is_error") is True:
                raise FableError(str(text or "Fable provider error"))
            if isinstance(text, str) and text.strip():
                texts.append(text.strip())
            combined = "\n\n".join(texts)
            if session_id and _complete(combined):
                process.stdin.close()
                process.wait(timeout=15)
                return Outcome(combined, MODEL, EFFORT, session_id, continuations)
            continuations += 1
            if continuations > 8:
                raise FableError("Fable did not reach a complete verdict after eight continuations")
            send(
                "Continue this same review from the exact point where it stopped. Do not restart "
                "or repeat completed material. Finish the reasoning and end with the required "
                "`FABLE_VERDICT: <short verdict>` line."
            )
    except BaseException as error:
        _stop(process)
        detail = "\n".join(stderr_tail[-5:]).strip()
        if detail and process.returncode:
            raise FableError(f"Fable failed: {detail}") from error
        raise


def _user_message(text: str) -> str:
    return json.dumps(
        {
            "type": "user",
            "message": {"role": "user", "content": [{"type": "text", "text": text}]},
        },
        separators=(",", ":"),
    )


def _complete(text: str) -> bool:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return bool(lines and lines[-1].startswith(MARKER) and lines[-1][len(MARKER) :].strip())


def _reader(name: str, stream: IO[str], events: queue.Queue[tuple[str, str | None]]) -> None:
    try:
        for line in stream:
            events.put((name, line))
    finally:
        events.put((name, None))


def _stop(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except OSError:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
