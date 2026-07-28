from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from codex_multiprovider.accounts.continuity import (
    AccountContinuity,
    ContinuityError,
    DesktopController,
)
from codex_multiprovider.accounts.model import Allowance, ResetCredit
from codex_multiprovider.accounts.registry import Registry, RegistryError
from codex_multiprovider.accounts.rpc import (
    AccountRpcError,
    AppServer,
    CodexAccountProvider,
    auth_fingerprint,
    parse_allowance,
)
from codex_multiprovider.config import Config
from codex_multiprovider.security import SecurityError


def _jwt(email: str) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).decode().rstrip("=")
    return f"e30.{payload}.signature"


def _auth(root: Path, email: str) -> Path:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "auth.json"
    path.write_text(json.dumps({"tokens": {"id_token": _jwt(email)}}), encoding="utf-8")
    path.chmod(0o600)
    return path


def _allowance(
    identity: str,
    used: int,
    *,
    resets_at: int = 2_000_000_000,
    credits: tuple[ResetCredit, ...] = (),
) -> Allowance:
    return Allowance(identity, "pro", used, resets_at, credits)


def _rate(used: int = 100) -> dict[str, Any]:
    return {
        "rateLimits": {
            "limitId": "codex",
            "primary": {
                "windowDurationMins": 300,
                "usedPercent": 0,
                "resetsAt": 1_999_000_000,
            },
            "secondary": {
                "windowDurationMins": 10080,
                "usedPercent": used,
                "resetsAt": 2_000_000_000,
            },
        },
        "rateLimitResetCredits": {
            "credits": [
                {"id": "credit-1", "status": "available", "resetType": "codexRateLimits"},
                {"id": "credit-2", "status": "used", "resetType": "codexRateLimits"},
            ]
        },
    }


def test_allowance_parser_uses_exact_weekly_window_and_opaque_identity(tmp_path: Path) -> None:
    allowance = parse_allowance(
        {"account": {"type": "chatgpt", "email": "Synthetic@Example.test", "planType": "pro"}},
        _rate(87),
    )
    assert allowance.used_percent == 87
    assert allowance.remaining_percent == 13
    assert allowance.exhausted is False
    assert len(allowance.credits) == 1
    assert "Synthetic" not in json.dumps(allowance.public())
    assert allowance.account_fingerprint == auth_fingerprint(
        _auth(tmp_path / "auth", "synthetic@example.test")
    )


def test_allowance_parser_fails_closed_on_ambiguous_weekly_windows() -> None:
    rate = _rate()
    rate["rateLimits"]["primary"]["windowDurationMins"] = 10080
    with pytest.raises(AccountRpcError, match="weekly_window_ambiguous"):
        parse_allowance(
            {"account": {"type": "chatgpt", "email": "a@example.test", "planType": "pro"}},
            rate,
        )


def test_account_provider_uses_canonical_rpc_methods(tmp_path: Path) -> None:
    executable = tmp_path / "codex"
    executable.write_text(
        f"""#!{sys.executable}
import json
import sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method = message["method"]
    if method == "initialize":
        result = {{"userAgent": "synthetic-agent"}}
    elif method == "account/read":
        assert message["params"] == {{"refreshToken": False}}
        result = {{"account": {{"type":"chatgpt","email":"rpc@example.test","planType":"pro"}}}}
    elif method == "account/rateLimits/read":
        result = {json.dumps(_rate(100))}
    elif method == "account/rateLimitResetCredit/consume":
        assert set(message["params"]) == {{"creditId", "idempotencyKey"}}
        result = {{"outcome": "reset"}}
    else:
        result = {{}}
    print(json.dumps({{"id": message["id"], "result": result}}), flush=True)
""",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    provider = CodexAccountProvider(str(executable))
    allowance = provider.observe()
    assert allowance.exhausted is True
    assert provider.consume_reset("credit-1", "idempotency-1") == "reset"


def test_app_server_closes_process_when_initialization_fails(tmp_path: Path) -> None:
    executable = tmp_path / "codex"
    executable.write_text(
        f"""#!{sys.executable}
import json
import sys
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        print(json.dumps({{"id": message["id"], "result": {{}}}}), flush=True)
""",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    server = AppServer(str(executable))
    with pytest.raises(AccountRpcError, match="initialize_response_invalid"):
        server.__enter__()
    assert server.process is None


def test_registry_requires_isolated_owner_only_auth_files(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "registry")
    primary = registry.register("primary", _auth(tmp_path / "primary", "a@example.test"))
    assert registry.profiles()["primary"] == primary
    assert "auth_path" not in primary.public()
    duplicate = _auth(tmp_path / "duplicate", "a@example.test")
    with pytest.raises(RegistryError, match="already registered"):
        registry.register("secondary", duplicate)
    loose = _auth(tmp_path / "loose", "b@example.test")
    loose.chmod(0o644)
    with pytest.raises(SecurityError, match="another user"):
        registry.register("loose", loose)


def test_arming_requires_real_continuity_choice(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "registry")
    with pytest.raises(RegistryError, match="two profiles"):
        registry.arm(use_banked_reset=False)
    assert registry.arm(use_banked_reset=True) == {
        "armed": True,
        "use_banked_reset": True,
    }
    assert registry.disarm() == {"armed": False, "use_banked_reset": False}


def test_account_switching_cannot_be_armed_before_supervised_proof(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "registry")
    registry.register("primary", _auth(tmp_path / "primary", "a@example.test"))
    registry.register("secondary", _auth(tmp_path / "secondary", "b@example.test"))
    with pytest.raises(RegistryError, match="prove switch-and-restore"):
        registry.arm(use_banked_reset=False)


def test_profile_registration_always_disarms_existing_automation(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "registry")
    registry.arm(use_banked_reset=True)
    registry.register("primary", _auth(tmp_path / "primary", "a@example.test"))
    assert registry.read()["policy"] == {"armed": False, "use_banked_reset": False}


class ResetProvider:
    def __init__(self, before: Allowance, *, fail: bool = False) -> None:
        self.allowance = before
        self.fail = fail
        self.consume_count = 0

    def observe(self) -> Allowance:
        return self.allowance

    def consume_reset(self, credit_id: str, idempotency_key: str) -> str:
        assert credit_id == "credit"
        assert idempotency_key
        self.consume_count += 1
        if self.fail:
            raise AccountRpcError("synthetic_uncertainty")
        self.allowance = _allowance(self.allowance.account_fingerprint, 0)
        return "reset"


class NoCreditProvider(ResetProvider):
    def consume_reset(self, credit_id: str, idempotency_key: str) -> str:
        assert credit_id and idempotency_key
        self.consume_count += 1
        return "noCredit"


class ConsumedWithoutCapacityProvider(ResetProvider):
    def consume_reset(self, credit_id: str, idempotency_key: str) -> str:
        assert credit_id and idempotency_key
        self.consume_count += 1
        self.allowance = _allowance(self.allowance.account_fingerprint, 100)
        return "reset"


def test_cycle_never_rotates_before_exhaustion(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "registry")
    registry.arm(use_banked_reset=True)
    provider = ResetProvider(_allowance("a" * 64, 99))
    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        provider_factory=lambda *_args, **_kwargs: provider,
    )
    result = continuity.cycle()
    assert result["action"] == "capacity_remains"
    assert provider.consume_count == 0


def test_cycle_consumes_exactly_one_banked_reset_and_verifies(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "registry")
    registry.arm(use_banked_reset=True)
    credit = ResetCredit("credit", "opaque")
    provider = ResetProvider(_allowance("a" * 64, 100, credits=(credit,)))
    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        provider_factory=lambda *_args, **_kwargs: provider,
    )
    assert continuity.cycle()["action"] == "reset_consumed"
    assert continuity.cycle()["action"] == "capacity_remains"
    assert provider.consume_count == 1
    state = registry.read()
    assert next(iter(state["attempts"].values()))["status"] == "verified"
    assert '"credit"' not in json.dumps(state)


def test_uncertain_reset_is_never_retried_for_same_period(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "registry")
    registry.arm(use_banked_reset=True)
    credit = ResetCredit("credit", "opaque")
    provider = ResetProvider(_allowance("a" * 64, 100, credits=(credit,)), fail=True)
    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        provider_factory=lambda *_args, **_kwargs: provider,
    )
    with pytest.raises(AccountRpcError, match="synthetic_uncertainty"):
        continuity.cycle()
    with pytest.raises(ContinuityError, match="unresolved reset attempt"):
        continuity.cycle()
    assert provider.consume_count == 1
    assert next(iter(registry.read()["attempts"].values()))["status"] == "uncertain"


def test_explicit_no_credit_falls_through_without_retrying_reset(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "registry")
    registry.arm(use_banked_reset=True)
    credit = ResetCredit("credit", "opaque")
    provider = NoCreditProvider(_allowance("a" * 64, 100, credits=(credit,)))
    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        provider_factory=lambda *_args, **_kwargs: provider,
    )
    assert continuity.cycle()["action"] == "no_eligible_profile"
    assert continuity.cycle()["action"] == "no_eligible_profile"
    assert provider.consume_count == 1
    assert next(iter(registry.read()["attempts"].values()))["status"] == "not_consumed"


def test_consumed_reset_without_capacity_falls_through_without_retry(
    tmp_path: Path,
) -> None:
    registry = Registry(tmp_path / "registry")
    registry.arm(use_banked_reset=True)
    credit = ResetCredit("credit", "opaque")
    provider = ConsumedWithoutCapacityProvider(_allowance("a" * 64, 100, credits=(credit,)))
    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        provider_factory=lambda *_args, **_kwargs: provider,
    )
    assert continuity.cycle()["action"] == "no_eligible_profile"
    assert continuity.cycle()["action"] == "no_eligible_profile"
    assert provider.consume_count == 1
    assert next(iter(registry.read()["attempts"].values()))["status"] == "verified"


class AuthAwareProvider:
    def __init__(self, live: Path, values: dict[str, Allowance]) -> None:
        self.live = live
        self.values = values

    def observe(self) -> Allowance:
        return self.values[auth_fingerprint(self.live)]

    def consume_reset(self, credit_id: str, idempotency_key: str) -> str:
        raise AssertionError("reset must not be called")


class FakeDesktop:
    def __init__(self, app: str | None = None) -> None:
        self.app = app
        self.allow_restart: bool | None = None
        self.reopened: list[str] = []

    def quiesce(self, *, allow_restart: bool) -> str | None:
        self.allow_restart = allow_restart
        if self.app and not allow_restart:
            raise ContinuityError("desktop restart was not authorized")
        return self.app

    def reopen(self, app: str) -> None:
        self.reopened.append(app)


def test_desktop_controller_restart_is_explicit_and_fixed_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running = True
    commands: list[list[str]] = []

    def run(command: list[str], **_kwargs: Any) -> Any:
        nonlocal running
        commands.append(command)
        if command == ["/bin/ps", "-axo", "comm="]:
            output = (
                "/Users/synthetic/Applications/ChatGPT.app/Contents/MacOS/ChatGPT\n"
                if running
                else ""
            )
            return SimpleNamespace(stdout=output)
        if command[0] == "/usr/bin/osascript":
            running = False
        return SimpleNamespace(stdout="")

    monkeypatch.setattr("codex_multiprovider.accounts.continuity.subprocess.run", run)
    controller = DesktopController()
    with pytest.raises(ContinuityError, match="explicitly enable"):
        controller.quiesce(allow_restart=False)
    assert controller.quiesce(allow_restart=True) == "ChatGPT"
    controller.reopen("ChatGPT")
    assert ["/usr/bin/open", "-a", "ChatGPT"] in commands
    with pytest.raises(ContinuityError, match="unknown"):
        controller.reopen("SyntheticApp")


class FixedProvider:
    def __init__(self, value: Allowance) -> None:
        self.value = value

    def observe(self) -> Allowance:
        return self.value

    def consume_reset(self, credit_id: str, idempotency_key: str) -> str:
        raise AssertionError("reset must not be called")


def test_exhausted_cycle_selects_most_remaining_independent_account(tmp_path: Path) -> None:
    live = _auth(tmp_path / "live", "primary@example.test")
    primary_copy = _auth(tmp_path / "primary", "primary@example.test")
    secondary = _auth(tmp_path / "secondary", "secondary@example.test")
    tertiary = _auth(tmp_path / "tertiary", "tertiary@example.test")
    values = {
        auth_fingerprint(live): _allowance(auth_fingerprint(live), 100),
        auth_fingerprint(secondary): _allowance(auth_fingerprint(secondary), 20),
        auth_fingerprint(tertiary): _allowance(auth_fingerprint(tertiary), 50),
    }
    registry = Registry(tmp_path / "registry")
    primary_profile = registry.register("primary", primary_copy)
    secondary_profile = registry.register("secondary", secondary)
    tertiary_profile = registry.register("tertiary", tertiary)
    registry.record_switch_proof(primary_profile, secondary_profile)
    registry.record_switch_proof(primary_profile, tertiary_profile)
    registry.arm(use_banked_reset=False)

    def factory(_executable: str, *, codex_home: Path | None = None) -> Any:
        if codex_home is None:
            return AuthAwareProvider(live, values)
        return FixedProvider(values[auth_fingerprint(codex_home / "auth.json")])

    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        live_auth_path=live,
        provider_factory=factory,
        desktop_controller=FakeDesktop(),  # type: ignore[arg-type]
    )
    result = continuity.cycle()
    assert result["action"] == "switched"
    assert result["profile"] == "secondary"
    assert auth_fingerprint(live) == auth_fingerprint(secondary)


def test_automatic_switch_refuses_an_unregistered_active_identity(tmp_path: Path) -> None:
    live = _auth(tmp_path / "live", "third@example.test")
    primary = _auth(tmp_path / "primary", "primary@example.test")
    secondary = _auth(tmp_path / "secondary", "secondary@example.test")
    values = {
        auth_fingerprint(live): _allowance(auth_fingerprint(live), 100),
        auth_fingerprint(primary): _allowance(auth_fingerprint(primary), 10),
        auth_fingerprint(secondary): _allowance(auth_fingerprint(secondary), 20),
    }
    registry = Registry(tmp_path / "registry")
    primary_profile = registry.register("primary", primary)
    secondary_profile = registry.register("secondary", secondary)
    registry.record_switch_proof(primary_profile, secondary_profile)
    registry.arm(use_banked_reset=False)

    def factory(_executable: str, *, codex_home: Path | None = None) -> Any:
        if codex_home is None:
            return AuthAwareProvider(live, values)
        return FixedProvider(values[auth_fingerprint(codex_home / "auth.json")])

    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        live_auth_path=live,
        provider_factory=factory,
        desktop_controller=FakeDesktop(),  # type: ignore[arg-type]
    )
    with pytest.raises(ContinuityError, match="active account to remain registered"):
        continuity.cycle()
    assert auth_fingerprint(live) not in {
        primary_profile.account_fingerprint,
        secondary_profile.account_fingerprint,
    }


def test_manual_activation_can_replace_an_unregistered_active_identity(tmp_path: Path) -> None:
    live = _auth(tmp_path / "live", "unregistered@example.test")
    target_path = _auth(tmp_path / "target", "target@example.test")
    before = _allowance(auth_fingerprint(live), 40)
    target = _allowance(auth_fingerprint(target_path), 10)
    values = {
        before.account_fingerprint: before,
        target.account_fingerprint: target,
    }
    registry = Registry(tmp_path / "registry")
    registry.register("target", target_path)
    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        live_auth_path=live,
        provider_factory=lambda *_args, **_kwargs: AuthAwareProvider(live, values),
        desktop_controller=FakeDesktop(),  # type: ignore[arg-type]
    )
    result = continuity.activate("target")
    assert result["action"] == "activated"
    assert result["profile"] == "target"
    assert auth_fingerprint(live) == target.account_fingerprint


def test_registry_prunes_stale_switch_proofs_on_profile_refresh(tmp_path: Path) -> None:
    registry = Registry(tmp_path / "registry")
    primary = registry.register("primary", _auth(tmp_path / "primary", "a@example.test"))
    secondary = registry.register("secondary", _auth(tmp_path / "secondary", "b@example.test"))
    registry.record_switch_proof(primary, secondary)
    state = registry.read()
    state["verified_profiles"].append("stale-fingerprint")
    registry.write(state)
    assert registry.arm(use_banked_reset=False)["armed"] is True

    refreshed = registry.register(
        "primary", _auth(tmp_path / "primary-refreshed", "new-a@example.test")
    )
    verified = registry.read()["verified_profiles"]
    assert verified == [secondary.account_fingerprint]
    assert refreshed.account_fingerprint not in verified
    with pytest.raises(RegistryError, match="prove switch-and-restore"):
        registry.arm(use_banked_reset=False)


def test_supervised_switch_and_restore_unlocks_automatic_continuity(tmp_path: Path) -> None:
    live = _auth(tmp_path / "live", "primary@example.test")
    primary_copy = _auth(tmp_path / "primary", "primary@example.test")
    secondary = _auth(tmp_path / "secondary", "secondary@example.test")
    values = {
        auth_fingerprint(live): _allowance(auth_fingerprint(live), 100),
        auth_fingerprint(secondary): _allowance(auth_fingerprint(secondary), 20),
    }
    registry = Registry(tmp_path / "registry")
    primary_identity = auth_fingerprint(live)
    registry.register("primary", primary_copy)
    registry.register("secondary", secondary)

    def factory(_executable: str, *, codex_home: Path | None = None) -> Any:
        if codex_home is None:
            return AuthAwareProvider(live, values)
        return FixedProvider(values[auth_fingerprint(codex_home / "auth.json")])

    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        live_auth_path=live,
        provider_factory=factory,
        desktop_controller=FakeDesktop(),  # type: ignore[arg-type]
    )
    result = continuity.prove_switch_and_restore("secondary")
    assert result["action"] == "switch_and_restore_verified"
    assert result["source"] == "primary"
    assert auth_fingerprint(live) == primary_identity
    assert registry.arm(use_banked_reset=False)["armed"] is True


def test_switch_is_atomic_and_identity_verified(tmp_path: Path) -> None:
    live = _auth(tmp_path / "live", "primary@example.test")
    target_path = _auth(tmp_path / "secondary", "secondary@example.test")
    before = _allowance(auth_fingerprint(live), 100)
    target = _allowance(auth_fingerprint(target_path), 25)
    provider = AuthAwareProvider(
        live, {before.account_fingerprint: before, target.account_fingerprint: target}
    )
    desktop = FakeDesktop("ChatGPT")
    registry = Registry(tmp_path / "registry")
    profile = registry.register("secondary", target_path)
    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        live_auth_path=live,
        provider_factory=lambda *_args, **_kwargs: provider,
        restart_desktop=True,
        desktop_controller=desktop,  # type: ignore[arg-type]
    )
    assert continuity._switch(before, profile, expected=target) == target
    assert auth_fingerprint(live) == target.account_fingerprint
    assert desktop.allow_restart is True
    assert desktop.reopened == ["ChatGPT"]


def test_failed_switch_restores_the_source_identity(tmp_path: Path) -> None:
    live = _auth(tmp_path / "live", "primary@example.test")
    target_path = _auth(tmp_path / "secondary", "secondary@example.test")
    before = _allowance(auth_fingerprint(live), 100)
    target_identity = auth_fingerprint(target_path)
    wrong = _allowance("f" * 64, 0)
    provider = AuthAwareProvider(live, {before.account_fingerprint: before, target_identity: wrong})
    desktop = FakeDesktop("Codex")
    registry = Registry(tmp_path / "registry")
    profile = registry.register("secondary", target_path)
    continuity = AccountContinuity(
        config=Config(real_codex="/bin/true"),
        registry=registry,
        live_auth_path=live,
        provider_factory=lambda *_args, **_kwargs: provider,
        restart_desktop=True,
        desktop_controller=desktop,  # type: ignore[arg-type]
    )
    with pytest.raises(ContinuityError, match="target identity verification failed"):
        continuity._switch(before, profile)
    assert auth_fingerprint(live) == before.account_fingerprint
    assert desktop.reopened == ["Codex"]
