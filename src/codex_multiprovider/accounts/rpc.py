from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import subprocess
import time
from pathlib import Path
from typing import Any

from .model import Allowance, ResetCredit

WEEKLY_MINUTES = 7 * 24 * 60
REQUEST_TIMEOUT_SECONDS = 12.0


class AccountRpcError(RuntimeError):
    pass


class AppServer:
    def __init__(
        self,
        executable: str,
        *,
        codex_home: Path | None = None,
    ) -> None:
        self.executable = str(Path(executable).expanduser().resolve(strict=True))
        self.codex_home = codex_home.resolve(strict=True) if codex_home else None
        self.process: subprocess.Popen[str] | None = None
        self.counter = 0

    def __enter__(self) -> AppServer:
        environment = dict(os.environ)
        if self.codex_home is not None:
            environment["CODEX_HOME"] = str(self.codex_home)
        try:
            self.process = subprocess.Popen(
                [self.executable, "app-server", "--stdio"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env=environment,
            )
        except OSError as error:
            raise AccountRpcError("app_server_start_failed") from error
        try:
            initialized = self.request(
                "initialize",
                {
                    "clientInfo": {"name": "codex-multiprovider", "version": "1"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            user_agent = initialized.get("userAgent")
            if not isinstance(user_agent, str) or not user_agent:
                raise AccountRpcError("initialize_response_invalid")
            self.notify("initialized")
            return self
        except Exception:
            self.close()
            raise

    def __exit__(self, *_args: object) -> None:
        self.close()

    def notify(self, method: str) -> None:
        self._send({"method": method})

    def request(self, method: str, params: object) -> dict[str, Any]:
        self.counter += 1
        request_id = self.counter
        self._send({"id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + REQUEST_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            message = self._read(deadline - time.monotonic())
            if message.get("id") != request_id:
                continue
            if "error" in message:
                error = message.get("error")
                code = error.get("code") if isinstance(error, dict) else "unknown"
                raise AccountRpcError(f"rpc_{method.replace('/', '_')}_{str(code)[:40]}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise AccountRpcError("rpc_result_invalid")
            return result
        raise AccountRpcError(f"rpc_{method.replace('/', '_')}_timeout")

    def _send(self, value: dict[str, object]) -> None:
        if self.process is None or self.process.stdin is None:
            raise AccountRpcError("app_server_not_initialized")
        try:
            self.process.stdin.write(json.dumps(value, separators=(",", ":")) + "\n")
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as error:
            raise AccountRpcError("rpc_send_failed") from error

    def _read(self, timeout: float) -> dict[str, Any]:
        if self.process is None or self.process.stdout is None:
            raise AccountRpcError("app_server_not_initialized")
        ready, _, _ = select.select([self.process.stdout.fileno()], [], [], max(0.0, timeout))
        if not ready:
            raise AccountRpcError("rpc_timeout")
        line = self.process.stdout.readline()
        if not line:
            raise AccountRpcError("rpc_eof")
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise AccountRpcError("rpc_invalid_json") from error
        if not isinstance(value, dict):
            raise AccountRpcError("rpc_invalid_message")
        return value

    def close(self) -> None:
        process = self.process
        self.process = None
        if process is None:
            return
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


class CodexAccountProvider:
    def __init__(self, executable: str, *, codex_home: Path | None = None) -> None:
        self.executable = executable
        self.codex_home = codex_home

    def observe(self) -> Allowance:
        with AppServer(self.executable, codex_home=self.codex_home) as session:
            account = session.request("account/read", {"refreshToken": False})
            limits = session.request("account/rateLimits/read", None)
            return parse_allowance(account, limits)

    def consume_reset(self, credit_id: str, idempotency_key: str) -> str:
        if not credit_id or not idempotency_key:
            raise AccountRpcError("reset_request_invalid")
        with AppServer(self.executable, codex_home=self.codex_home) as session:
            result = session.request(
                "account/rateLimitResetCredit/consume",
                {"creditId": credit_id, "idempotencyKey": idempotency_key},
            )
        outcome = result.get("outcome")
        if outcome not in {"reset", "nothingToReset", "noCredit", "alreadyRedeemed"}:
            raise AccountRpcError("reset_response_invalid")
        return str(outcome)


def parse_allowance(account_result: dict[str, Any], rate_result: dict[str, Any]) -> Allowance:
    account = account_result.get("account")
    if not isinstance(account, dict) or account.get("type") != "chatgpt":
        raise AccountRpcError("chatgpt_account_unavailable")
    email = account.get("email")
    plan_type = account.get("planType")
    if not isinstance(email, str) or "@" not in email:
        raise AccountRpcError("account_identity_unavailable")
    if not isinstance(plan_type, str) or not plan_type or plan_type == "unknown":
        raise AccountRpcError("plan_type_unavailable")
    limits = rate_result.get("rateLimits")
    if not isinstance(limits, dict) or limits.get("limitId") != "codex":
        raise AccountRpcError("canonical_codex_limit_unavailable")
    windows = [
        window
        for name in ("primary", "secondary")
        if isinstance((window := limits.get(name)), dict)
        and window.get("windowDurationMins") == WEEKLY_MINUTES
    ]
    if len(windows) != 1:
        raise AccountRpcError("weekly_window_ambiguous")
    used = windows[0].get("usedPercent")
    resets_at = windows[0].get("resetsAt")
    if type(used) is not int or not 0 <= used <= 100:
        raise AccountRpcError("weekly_used_percent_invalid")
    if type(resets_at) is not int or resets_at <= 0:
        raise AccountRpcError("weekly_reset_time_invalid")
    summary = rate_result.get("rateLimitResetCredits")
    if not isinstance(summary, dict) or not isinstance(summary.get("credits"), list):
        raise AccountRpcError("reset_credit_details_unavailable")
    credits: list[ResetCredit] = []
    for value in summary["credits"]:
        if not isinstance(value, dict):
            raise AccountRpcError("reset_credit_invalid")
        credit_id = value.get("id")
        if value.get("status") == "available" and value.get("resetType") == "codexRateLimits":
            if not isinstance(credit_id, str) or not credit_id:
                raise AccountRpcError("reset_credit_invalid")
            credits.append(
                ResetCredit(
                    credit_id,
                    hashlib.sha256(f"codex-reset-credit:{credit_id}".encode()).hexdigest(),
                )
            )
    return Allowance(
        account_fingerprint=hashlib.sha256(email.strip().lower().encode()).hexdigest(),
        plan_type=plan_type,
        used_percent=used,
        resets_at=resets_at,
        credits=tuple(credits),
    )


def auth_fingerprint(path: Path) -> str:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        tokens = value.get("tokens") if isinstance(value, dict) else None
        encoded = tokens.get("id_token") if isinstance(tokens, dict) else None
        if not isinstance(encoded, str):
            raise ValueError
        parts = encoded.split(".")
        if len(parts) != 3:
            raise ValueError
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        email = claims.get("email") if isinstance(claims, dict) else None
        if not isinstance(email, str) or "@" not in email:
            raise ValueError
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise AccountRpcError("auth_identity_unavailable") from error
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()
