from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CAPABILITIES_SCHEMA = "dev.aiaccounts.claude-route-capabilities.v2"
MANAGED_CONTEXT_SCHEMA = "dev.aiaccounts.claude-route-launch-context.v2"
DISCOVERY_CONTEXT_SCHEMA = "dev.aiaccounts.claude-route-discovery-context.v2"
OBSERVATION_SCHEMA = "dev.aiaccounts.model-route-observation.v2"
LAUNCHER_PROTOCOL = "dev.aiaccounts.claude-route-launcher.v2"
EXECUTABLE_IDENTITY_SCHEMA = "dev.aiaccounts.claude-executable-identity.v1"
LAUNCHER_COMMAND = "ai-account-claude-route"
CONSUMER_ID = "codex-multiprovider"
COMMAND_TIMEOUT_SECONDS = 15

ROUTE_MODE_ENV = "AI_ACCOUNT_ROUTE_MODE"
ROUTE_CONSUMER_ENV = "AI_ACCOUNT_ROUTE_CONSUMER_ID"
ROUTE_SESSION_ENV = "AI_ACCOUNT_ROUTE_SESSION_ID"
ROUTE_MODEL_ENV = "AI_ACCOUNT_ROUTE_MODEL"
ROUTE_ID_ENV = "AI_ACCOUNT_ROUTE_ID"
ROUTE_EPOCH_ENV = "AI_ACCOUNT_ROUTE_EPOCH"
ROUTE_PROFILE_ENV = "AI_ACCOUNT_ROUTE_PROFILE"
ROUTE_PACKAGE_SHA256_ENV = "AI_ACCOUNT_ROUTE_PACKAGE_SHA256"
ROUTE_ACCOUNT_REF_ENV = "AI_ACCOUNT_ROUTE_ACCOUNT_REF"
ROUTE_CREDENTIAL_REF_ENV = "AI_ACCOUNT_ROUTE_CREDENTIAL_REF"
ROUTE_CLAUDE_EXECUTABLE_ENV = "AI_ACCOUNT_ROUTE_CLAUDE_EXECUTABLE"
ROUTE_CLAUDE_EXECUTABLE_SHA256_ENV = "AI_ACCOUNT_ROUTE_CLAUDE_EXECUTABLE_SHA256"
ROUTE_CLAUDE_VERSION_ENV = "AI_ACCOUNT_ROUTE_CLAUDE_VERSION"

MANAGED_ROUTE_ENV = frozenset(
    {
        ROUTE_MODE_ENV,
        ROUTE_CONSUMER_ENV,
        ROUTE_SESSION_ENV,
        ROUTE_MODEL_ENV,
        ROUTE_ID_ENV,
        ROUTE_EPOCH_ENV,
        ROUTE_PROFILE_ENV,
        ROUTE_PACKAGE_SHA256_ENV,
        ROUTE_ACCOUNT_REF_ENV,
        ROUTE_CREDENTIAL_REF_ENV,
        ROUTE_CLAUDE_EXECUTABLE_ENV,
        ROUTE_CLAUDE_EXECUTABLE_SHA256_ENV,
        ROUTE_CLAUDE_VERSION_ENV,
    }
)
DISCOVERY_ROUTE_ENV = frozenset(
    {
        ROUTE_MODE_ENV,
        ROUTE_MODEL_ENV,
        ROUTE_PROFILE_ENV,
        ROUTE_PACKAGE_SHA256_ENV,
        ROUTE_ACCOUNT_REF_ENV,
        ROUTE_CREDENTIAL_REF_ENV,
        ROUTE_CLAUDE_EXECUTABLE_ENV,
        ROUTE_CLAUDE_EXECUTABLE_SHA256_ENV,
        ROUTE_CLAUDE_VERSION_ENV,
    }
)

_HASH = re.compile(r"^[0-9a-f]{64}$")
_REF = re.compile(r"^sha256:[0-9a-f]{64}$")


class ClaudeRouteError(RuntimeError):
    """AI Accounts could not provide a model-fixed Claude launch."""


class _RouteRefused(ClaudeRouteError):
    def __init__(self, code: str) -> None:
        self.code = code
        if code in {"route_not_found", "route_rebind_required", "route_continuity_unavailable"}:
            message = (
                "AI Accounts cannot safely continue this Claude session; "
                "start a new task or repair the managed route"
            )
        elif code == "no_eligible_capacity":
            message = "No eligible AI Accounts capacity is available for this Claude model"
        else:
            message = "AI Accounts refused the Claude route request"
        super().__init__(message)


@dataclass(frozen=True, repr=False)
class ClaudeLaunch:
    cli_path: str
    config_dir: str
    environment: dict[str, str]
    mode: str
    profile: str
    account_ref: str
    model: str
    route_epoch: int | None = None


class AIAccountsClaudeRoute:
    """Secret-free client for AI Accounts' exact-model Claude launcher."""

    def __init__(self, ai_account_bin: str) -> None:
        candidate = (
            ai_account_bin
            if os.path.sep in ai_account_bin
            else shutil.which(ai_account_bin)
        )
        if not candidate:
            raise ClaudeRouteError("AI Accounts is not installed")
        self.ai_account_bin = str(Path(candidate).expanduser().resolve(strict=True))
        capabilities = self._command("route", "capabilities")
        self.launcher_path, self.package_sha256, self.exact_models = self._capabilities(
            capabilities
        )

    @classmethod
    def discover(cls) -> AIAccountsClaudeRoute:
        return cls(os.environ.get("CODEX_MULTIPROVIDER_AI_ACCOUNT", "ai-account"))

    def supports(self, model: str) -> bool:
        return model in self.exact_models

    def launch(
        self, *, thread_id: str, model: str, expected_route_epoch: int | None = None
    ) -> ClaudeLaunch:
        if model not in self.exact_models:
            raise ClaudeRouteError("AI Accounts does not advertise the requested Claude model")
        if expected_route_epoch is not None:
            payload = self._command(
                "route",
                "launch-context",
                "--consumer-id",
                CONSUMER_ID,
                "--session",
                thread_id,
                "--model",
                model,
                "--expected-route-epoch",
                str(expected_route_epoch),
            )
            return self._launch(payload, thread_id=thread_id, model=model)
        try:
            payload = self._command(
                "route",
                "bootstrap-context",
                "--consumer-id",
                CONSUMER_ID,
                "--session",
                thread_id,
                "--model",
                model,
            )
        except _RouteRefused as error:
            if error.code != "no_eligible_capacity":
                raise
            payload = self._command(
                "route",
                "discovery-context",
                "--model",
                model,
            )
        return self._launch(payload, thread_id=thread_id, model=model)

    def record_outcome(self, launch: ClaudeLaunch, outcome: str) -> None:
        if outcome not in {"success", "credits", "rate_limit", "unentitled"}:
            raise ClaudeRouteError("unsupported Claude provider outcome")
        payload = self._command(
            "route",
            "observe",
            "--model",
            launch.model,
            "--profile",
            launch.profile,
            "--expected-account-ref",
            launch.account_ref,
            "--outcome",
            outcome,
        )
        if (
            payload.get("schema") != OBSERVATION_SCHEMA
            or payload.get("provider") != "claude"
            or payload.get("model") != launch.model
            or payload.get("profile") != launch.profile
            or payload.get("account_ref") != launch.account_ref
            or payload.get("outcome") != outcome
        ):
            raise ClaudeRouteError("AI Accounts returned an incompatible route observation")

    def promote(self, *, thread_id: str, launch: ClaudeLaunch) -> ClaudeLaunch | None:
        self.record_outcome(launch, "success")
        # A successful discovery becomes a durable route for the next turn. The
        # returned context is deliberately discarded; each launch is revalidated.
        if launch.mode == "discovery":
            payload = self._command(
                "route",
                "bootstrap-context",
                "--consumer-id",
                CONSUMER_ID,
                "--session",
                thread_id,
                "--model",
                launch.model,
            )
            return self._launch(payload, thread_id=thread_id, model=launch.model)
        return None

    def rebind_after_limit(
        self,
        *,
        thread_id: str,
        launch: ClaudeLaunch,
        claude_session_id: str,
    ) -> int | None:
        if launch.mode != "managed" or launch.route_epoch is None:
            return None
        payload = self._command(
            "route",
            "rebind-session",
            "--consumer-id",
            CONSUMER_ID,
            "--session",
            thread_id,
            "--model",
            launch.model,
            "--reason",
            "provider-limit",
            "--expected-route-epoch",
            str(launch.route_epoch),
            "--claude-session",
            claude_session_id,
        )
        epoch = payload.get("route_epoch")
        if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 1:
            raise ClaudeRouteError("AI Accounts returned an invalid rebound route epoch")
        return epoch

    def _command(self, *arguments: str) -> dict[str, Any]:
        try:
            result = subprocess.run(
                [self.ai_account_bin, *arguments],
                capture_output=True,
                text=True,
                check=False,
                timeout=COMMAND_TIMEOUT_SECONDS,
                env=_control_environment(),
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ClaudeRouteError("AI Accounts route control is unavailable") from error
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise ClaudeRouteError("AI Accounts returned an invalid route response") from error
        if not isinstance(payload, dict):
            raise ClaudeRouteError("AI Accounts returned an invalid route response")
        if result.returncode != 0:
            code = payload.get("error")
            raise _RouteRefused(code if isinstance(code, str) else "route_error")
        return payload

    @staticmethod
    def _capabilities(payload: dict[str, Any]) -> tuple[str, str, frozenset[str]]:
        models = payload.get("exact_models")
        route_environment = payload.get("route_environment")
        if (
            payload.get("schema") != CAPABILITIES_SCHEMA
            or payload.get("provider") != "claude"
            or payload.get("launcher_protocol") != LAUNCHER_PROTOCOL
            or payload.get("executable_identity_schema") != EXECUTABLE_IDENTITY_SCHEMA
            or payload.get("launcher_command") != LAUNCHER_COMMAND
            or payload.get("launcher_available") is not True
            or payload.get("context_schema") != MANAGED_CONTEXT_SCHEMA
            or payload.get("discovery_context_schema") != DISCOVERY_CONTEXT_SCHEMA
            or payload.get("credential_ref_scheme") != "sha256"
            or payload.get("model_fallback_disabled") is not True
            or not isinstance(models, list)
            or not models
            or not all(isinstance(model, str) and model for model in models)
            or not isinstance(route_environment, list)
            or not all(isinstance(name, str) for name in route_environment)
            or not MANAGED_ROUTE_ENV.issubset(route_environment)
        ):
            raise ClaudeRouteError("AI Accounts returned an incompatible launcher contract")
        launcher = _absolute_file(payload.get("launcher_path"), "launcher")
        package_sha256 = _sha256(payload.get("package_sha256"), "package")
        return launcher, package_sha256, frozenset(models)

    def _launch(
        self, payload: dict[str, Any], *, thread_id: str, model: str
    ) -> ClaudeLaunch:
        schema = payload.get("schema")
        if schema == MANAGED_CONTEXT_SCHEMA:
            mode = "managed"
        elif schema == DISCOVERY_CONTEXT_SCHEMA:
            mode = "discovery"
        else:
            raise ClaudeRouteError("AI Accounts returned an incompatible launch context")
        if payload.get("provider") != "claude" or payload.get("model") != model:
            raise ClaudeRouteError("AI Accounts returned the wrong Claude model")
        profile = _text(payload.get("profile"), "profile")
        account_ref = _ref(payload.get("account_ref"), "account")
        credential_ref = _ref(payload.get("credential_ref"), "credential")
        config_dir = _absolute_directory(payload.get("config_dir"), "config directory")
        executable = payload.get("claude_executable")
        if (
            not isinstance(executable, dict)
            or executable.get("schema") != EXECUTABLE_IDENTITY_SCHEMA
        ):
            raise ClaudeRouteError("AI Accounts returned an invalid Claude executable")
        executable_path = _absolute_file(executable.get("path"), "Claude executable")
        executable_sha256 = _sha256(executable.get("sha256"), "Claude executable")
        executable_version = _text(executable.get("version"), "Claude version")
        environment = {
            ROUTE_MODE_ENV: mode,
            ROUTE_MODEL_ENV: model,
            ROUTE_PROFILE_ENV: profile,
            ROUTE_PACKAGE_SHA256_ENV: self.package_sha256,
            ROUTE_ACCOUNT_REF_ENV: account_ref,
            ROUTE_CREDENTIAL_REF_ENV: credential_ref,
            ROUTE_CLAUDE_EXECUTABLE_ENV: executable_path,
            ROUTE_CLAUDE_EXECUTABLE_SHA256_ENV: executable_sha256,
            ROUTE_CLAUDE_VERSION_ENV: executable_version,
        }
        epoch: int | None = None
        if mode == "managed":
            route_id = _text(payload.get("route_id"), "route id")
            epoch = payload.get("route_epoch")
            if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 1:
                raise ClaudeRouteError("AI Accounts returned an invalid route epoch")
            environment.update(
                {
                    ROUTE_CONSUMER_ENV: CONSUMER_ID,
                    ROUTE_SESSION_ENV: thread_id,
                    ROUTE_ID_ENV: route_id,
                    ROUTE_EPOCH_ENV: str(epoch),
                }
            )
        expected = MANAGED_ROUTE_ENV if mode == "managed" else DISCOVERY_ROUTE_ENV
        if set(environment) != expected:
            raise ClaudeRouteError("AI Accounts launch environment is incomplete")
        return ClaudeLaunch(
            cli_path=self.launcher_path,
            config_dir=config_dir,
            environment=environment,
            mode=mode,
            profile=profile,
            account_ref=account_ref,
            model=model,
            route_epoch=epoch,
        )


def _control_environment() -> dict[str, str]:
    allowed = {"HOME", "PATH", "SHELL", "TMPDIR", "USER", "LOGNAME", "LANG"}
    return {name: value for name, value in os.environ.items() if name in allowed}


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ClaudeRouteError(f"AI Accounts {field} is missing")
    return value


def _sha256(value: object, field: str) -> str:
    if not isinstance(value, str) or _HASH.fullmatch(value) is None:
        raise ClaudeRouteError(f"AI Accounts {field} identity is invalid")
    return value


def _ref(value: object, field: str) -> str:
    if not isinstance(value, str) or _REF.fullmatch(value) is None:
        raise ClaudeRouteError(f"AI Accounts {field} binding is invalid")
    return value


def _absolute_file(value: object, field: str) -> str:
    path = _absolute_path(value, field)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ClaudeRouteError(f"AI Accounts {field} is unavailable")
    return str(path)


def _absolute_directory(value: object, field: str) -> str:
    path = _absolute_path(value, field)
    if not path.is_dir():
        raise ClaudeRouteError(f"AI Accounts {field} is unavailable")
    return str(path)


def _absolute_path(value: object, field: str) -> Path:
    if not isinstance(value, str) or not value:
        raise ClaudeRouteError(f"AI Accounts {field} is missing")
    path = Path(value)
    if not path.is_absolute() or os.path.normpath(value) != value:
        raise ClaudeRouteError(f"AI Accounts {field} is not an absolute path")
    return path
