from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

from codex_multiprovider.adviser.fable import (
    EFFORT,
    MARKER,
    MAX_NATIVE_SENTINEL,
    MODEL,
    FableError,
    run,
)


def _fake_cli(tmp_path: Path, *, model: str = MODEL) -> tuple[Path, Path]:
    arguments = tmp_path / "arguments.json"
    executable = tmp_path / "claude"
    executable.write_text(
        f"""#!{sys.executable}
import json
import sys
from pathlib import Path
Path({str(arguments)!r}).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
first = json.loads(sys.stdin.readline())
assert first["type"] == "user"
init = {{"type":"system","subtype":"init","model":{model!r},"session_id":"session-1"}}
partial = {{"type":"result","session_id":"session-1","is_error":False}}
partial["result"] = "Review in progress."
print(json.dumps(init), flush=True)
print(json.dumps(partial), flush=True)
second = json.loads(sys.stdin.readline())
assert "Continue this same review" in second["message"]["content"][0]["text"]
complete = {{"type":"result","session_id":"session-1","is_error":False}}
complete["result"] = "No material objection.\\nFABLE_VERDICT: READY"
print(json.dumps(complete), flush=True)
""",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    return executable, arguments


def test_fable_uses_exact_model_effort_read_only_tools_and_same_stream(tmp_path: Path) -> None:
    executable, argument_log = _fake_cli(tmp_path)
    config = tmp_path / "claude-config"
    config.mkdir()
    outcome = run(
        "Review this synthetic release candidate.",
        claude_cli=str(executable),
        claude_config_dir=str(config),
        cwd=tmp_path,
        timeout=5,
    )
    assert outcome.model == MODEL
    assert outcome.effort == EFFORT
    assert outcome.session_id == "session-1"
    assert outcome.continuations == 1
    assert outcome.text.splitlines()[-1] == f"{MARKER} READY"
    arguments = json.loads(argument_log.read_text(encoding="utf-8"))
    assert arguments[arguments.index("--model") + 1] == MODEL
    assert arguments[arguments.index("--effort") + 1] == EFFORT
    assert arguments[arguments.index("--tools") + 1] == "Read,Glob,Grep"
    assert arguments[arguments.index("--disallowedTools") + 1] == "Write,Edit,MultiEdit,Agent"
    assert "--no-session-persistence" in arguments
    settings = json.loads(arguments[arguments.index("--settings") + 1])
    assert settings["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == MAX_NATIVE_SENTINEL
    assert stat.S_ISREG(executable.stat().st_mode)


def test_fable_rejects_provider_model_drift(tmp_path: Path) -> None:
    executable, _arguments = _fake_cli(tmp_path, model="claude-opus-5")
    config = tmp_path / "claude-config"
    config.mkdir()
    with pytest.raises(FableError, match="model identity mismatch"):
        run(
            "Review this synthetic release candidate.",
            claude_cli=str(executable),
            claude_config_dir=str(config),
            cwd=tmp_path,
            timeout=5,
        )
