from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from codex_multiprovider.providers import claude_route
from codex_multiprovider.providers.claude_route import (
    CAPABILITIES_SCHEMA,
    DISCOVERY_CONTEXT_SCHEMA,
    EXECUTABLE_IDENTITY_SCHEMA,
    LAUNCHER_PROTOCOL,
    MANAGED_CONTEXT_SCHEMA,
    OBSERVATION_SCHEMA,
    AIAccountsClaudeRoute,
)


def _executable(path: Path) -> str:
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o700)
    return str(path)


def _capabilities(launcher: str) -> dict[str, Any]:
    return {
        "schema": CAPABILITIES_SCHEMA,
        "provider": "claude",
        "exact_models": ["claude-opus-5"],
        "launcher_protocol": LAUNCHER_PROTOCOL,
        "executable_identity_schema": EXECUTABLE_IDENTITY_SCHEMA,
        "launcher_command": "ai-account-claude-route",
        "launcher_path": launcher,
        "launcher_available": True,
        "package_sha256": "a" * 64,
        "context_schema": MANAGED_CONTEXT_SCHEMA,
        "discovery_context_schema": DISCOVERY_CONTEXT_SCHEMA,
        "credential_ref_scheme": "sha256",
        "route_environment": sorted(claude_route.MANAGED_ROUTE_ENV),
        "model_fallback_disabled": True,
    }


def _context(
    *, schema: str, config_dir: Path, executable: str, epoch: int | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": schema,
        "provider": "claude",
        "model": "claude-opus-5",
        "profile": "synthetic-profile",
        "account_ref": "sha256:" + "b" * 64,
        "credential_ref": "sha256:" + "c" * 64,
        "config_dir": str(config_dir),
        "claude_executable": {
            "schema": EXECUTABLE_IDENTITY_SCHEMA,
            "path": executable,
            "sha256": "d" * 64,
            "version": "5.0.0",
        },
    }
    if epoch is not None:
        payload.update({"route_id": "synthetic-route", "route_epoch": epoch})
    return payload


def test_discovery_success_is_promoted_to_managed_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ai_account = _executable(tmp_path / "ai-account")
    launcher = _executable(tmp_path / "ai-account-claude-route")
    claude = _executable(tmp_path / "claude")
    config_dir = tmp_path / "managed-claude"
    config_dir.mkdir()
    responses = [
        (0, _capabilities(launcher)),
        (3, {"error": "no_eligible_capacity"}),
        (
            0,
            _context(
                schema=DISCOVERY_CONTEXT_SCHEMA,
                config_dir=config_dir,
                executable=claude,
            ),
        ),
        (
            0,
            {
                "schema": OBSERVATION_SCHEMA,
                "provider": "claude",
                "model": "claude-opus-5",
                "profile": "synthetic-profile",
                "account_ref": "sha256:" + "b" * 64,
                "outcome": "success",
            },
        ),
        (
            0,
            _context(
                schema=MANAGED_CONTEXT_SCHEMA,
                config_dir=config_dir,
                executable=claude,
                epoch=4,
            ),
        ),
    ]
    commands: list[list[str]] = []

    def run(command: list[str], **_values: Any) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        code, payload = responses.pop(0)
        return subprocess.CompletedProcess(command, code, json.dumps(payload), "")

    monkeypatch.setattr(claude_route.subprocess, "run", run)
    route = AIAccountsClaudeRoute(ai_account)
    launch = route.launch(thread_id="thread-1", model="claude-opus-5")
    assert launch.mode == "discovery"
    assert launch.route_epoch is None
    assert set(launch.environment) == claude_route.DISCOVERY_ROUTE_ENV
    managed = route.promote(thread_id="thread-1", launch=launch)
    assert managed is not None
    assert managed.route_epoch == 4
    assert set(managed.environment) == claude_route.MANAGED_ROUTE_ENV
    assert not responses
    assert [command[2] for command in commands] == [
        "capabilities",
        "bootstrap-context",
        "discovery-context",
        "observe",
        "bootstrap-context",
    ]
