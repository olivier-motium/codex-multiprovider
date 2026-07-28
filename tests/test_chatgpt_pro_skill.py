from __future__ import annotations

import importlib.util
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "chatgpt-pro-browser"
HELPER = SKILL / "scripts" / "session_artifact.py"


def load_helper() -> ModuleType:
    spec = importlib.util.spec_from_file_location("chatgpt_pro_session_artifact", HELPER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_helper(
    *arguments: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HELPER), *arguments],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


def receipt(stdout: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in stdout.splitlines() if "=" in line)


def test_skill_has_only_public_portable_files() -> None:
    files = {
        path.relative_to(SKILL).as_posix()
        for path in SKILL.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    assert files == {
        "SKILL.md",
        "agents/openai.yaml",
        "scripts/session_artifact.py",
    }
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert "/Users/" not in text
    assert "Olivier" not in text


def test_new_uses_codex_home_and_creates_private_artifact(tmp_path: Path) -> None:
    codex_home = tmp_path / "codex-home"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    env = dict(os.environ, CODEX_HOME=str(codex_home), CODEX_THREAD_ID="synthetic-thread")
    result = run_helper(
        "new",
        "--objective",
        "Review a synthetic change",
        "--workspace",
        str(workspace),
        env=env,
    )
    assert result.returncode == 0, result.stderr
    values = receipt(result.stdout)
    path = Path(values["path"])
    assert path.is_relative_to(codex_home / "pro-sessions")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    state = load_helper().load_artifact(path)
    assert state["status"] == "draft"
    assert state["origin_codex_thread"] == "synthetic-thread"


def test_checkpoint_sanitizes_url_and_enforces_compare_and_swap(tmp_path: Path) -> None:
    created = run_helper(
        "new",
        "--objective",
        "Synthetic handoff",
        "--workspace",
        str(tmp_path),
        "--root",
        str(tmp_path / "sessions"),
    )
    assert created.returncode == 0, created.stderr
    values = receipt(created.stdout)
    path = Path(values["path"])
    checkpoint = run_helper(
        "checkpoint",
        str(path),
        "--expected-updated-at",
        values["updated_at"],
        "--status",
        "waiting_for_pro",
        "--conversation-url",
        "https://www.chatgpt.com/c/synthetic-id?token=secret#fragment",
        "--model-family",
        "GPT synthetic",
        "--intelligence-mode",
        "Pro",
        "--last-exchange",
        "Sent a synthetic prompt; response pending.",
        "--next-action",
        "Inspect the response.",
        "--note",
        "Confirmed the synthetic send.",
    )
    assert checkpoint.returncode == 0, checkpoint.stderr
    state = load_helper().load_artifact(path)
    assert state["conversation_url"] == "https://chatgpt.com/c/synthetic-id"
    assert "secret" not in path.read_text(encoding="utf-8")
    stale = run_helper(
        "checkpoint",
        str(path),
        "--expected-updated-at",
        values["updated_at"],
        "--status",
        "complete",
        "--note",
        "Stale update.",
    )
    assert stale.returncode == 2
    assert "compare-and-swap failed" in stale.stderr


def test_status_invariants_fail_closed(tmp_path: Path) -> None:
    created = run_helper(
        "new",
        "--objective",
        "Synthetic handoff",
        "--root",
        str(tmp_path / "sessions"),
    )
    values = receipt(created.stdout)
    missing_live_proof = run_helper(
        "checkpoint",
        values["path"],
        "--expected-updated-at",
        values["updated_at"],
        "--status",
        "ready_for_codex",
        "--last-exchange",
        "Synthetic response.",
        "--note",
        "No browser proof.",
    )
    assert missing_live_proof.returncode == 2
    assert "confirmed stable conversation URL" in missing_live_proof.stderr


def test_latest_rejects_world_readable_artifacts(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    created = run_helper("new", "--objective", "Synthetic handoff", "--root", str(root))
    path = Path(receipt(created.stdout)["path"])
    path.chmod(0o644)
    latest = run_helper("latest", "--root", str(root))
    assert latest.returncode == 2
    assert "permissions must be private" in latest.stderr


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="symlinks unavailable")
def test_new_refuses_symlinked_private_root(tmp_path: Path) -> None:
    actual = tmp_path / "actual"
    actual.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(actual, target_is_directory=True)
    result = run_helper("new", "--objective", "Synthetic handoff", "--root", str(linked))
    assert result.returncode == 2
    assert "must not be a symlink" in result.stderr
