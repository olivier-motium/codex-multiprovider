from __future__ import annotations

import hashlib
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Protocol

from ..config import Config
from ..security import atomic_write, validate_private_file
from .model import Allowance, Profile
from .registry import Registry
from .rpc import AccountRpcError, CodexAccountProvider, auth_fingerprint


class ContinuityError(RuntimeError):
    pass


class Provider(Protocol):
    def observe(self) -> Allowance: ...

    def consume_reset(self, credit_id: str, idempotency_key: str) -> str: ...


class DesktopController:
    APPS = (
        ("ChatGPT", "/Applications/ChatGPT.app/Contents/MacOS/ChatGPT"),
        ("Codex", "/Applications/Codex.app/Contents/MacOS/Codex"),
    )

    def running_apps(self) -> list[str]:
        try:
            result = subprocess.run(
                ["/bin/ps", "-axo", "comm="],
                check=True,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise ContinuityError("desktop state could not be observed") from error
        commands = {Path(line.strip()).name for line in result.stdout.splitlines() if line.strip()}
        return [name for name, executable in self.APPS if Path(executable).name in commands]

    def quiesce(self, *, allow_restart: bool) -> str | None:
        running = self.running_apps()
        if not running:
            return None
        if len(running) != 1:
            raise ContinuityError("multiple Codex desktop applications are running")
        if not allow_restart:
            raise ContinuityError(
                "desktop is running; quit it or explicitly enable desktop restart"
            )
        app = running[0]
        try:
            subprocess.run(
                ["/usr/bin/osascript", "-e", f'tell application "{app}" to quit'],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise ContinuityError("desktop quit request failed") from error
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if app not in self.running_apps():
                return app
            time.sleep(0.2)
        raise ContinuityError("desktop did not quit before the continuity timeout")

    @staticmethod
    def reopen(app: str) -> None:
        if app not in {name for name, _executable in DesktopController.APPS}:
            raise ContinuityError("refusing to open an unknown desktop application")
        try:
            subprocess.run(
                ["/usr/bin/open", "-a", app],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise ContinuityError(
                "account identity is verified but the desktop could not be reopened"
            ) from error


class AccountContinuity:
    def __init__(
        self,
        *,
        config: Config | None = None,
        registry: Registry | None = None,
        live_auth_path: Path | None = None,
        provider_factory: Any = CodexAccountProvider,
        restart_desktop: bool = False,
        desktop_controller: DesktopController | None = None,
    ) -> None:
        self.config = config or Config.load()
        if not self.config.real_codex:
            raise ContinuityError("real Codex executable is not configured")
        self.registry = registry or Registry()
        self.live_auth_path = (live_auth_path or Path.home() / ".codex" / "auth.json").expanduser()
        self.provider_factory = provider_factory
        self.restart_desktop = restart_desktop
        self.desktop = desktop_controller or DesktopController()

    def status(self) -> dict[str, Any]:
        with self.registry.locked():
            state = self.registry.read()
            profiles = self.registry.profiles(state)
        current = self._live_provider().observe()
        active = next(
            (
                profile.name
                for profile in profiles.values()
                if profile.account_fingerprint == current.account_fingerprint
            ),
            None,
        )
        return {
            "policy": dict(state["policy"]),
            "profiles": [profile.public() for profile in profiles.values()],
            "active_profile": active,
            "allowance": current.public(),
        }

    def activate(self, name: str) -> dict[str, Any]:
        with self.registry.locked():
            state = self.registry.read()
            profile = self.registry.profiles(state).get(name)
            if profile is None:
                raise ContinuityError("unknown account profile")
            before = self._live_provider().observe()
            after = self._switch(before, profile)
            return {"action": "activated", "profile": name, "allowance": after.public()}

    def prove_switch_and_restore(self, target_name: str) -> dict[str, Any]:
        with self.registry.locked():
            state = self.registry.read()
            profiles = self.registry.profiles(state)
            before = self._live_provider().observe()
            source = next(
                (
                    profile
                    for profile in profiles.values()
                    if profile.account_fingerprint == before.account_fingerprint
                ),
                None,
            )
            target = profiles.get(target_name)
            if source is None:
                raise ContinuityError("the active account must be a registered profile")
            if Path(source.auth_path).resolve() == self.live_auth_path.resolve():
                raise ContinuityError("the active profile must be an isolated auth copy")
            if target is None or target.account_fingerprint == source.account_fingerprint:
                raise ContinuityError("switch proof needs a distinct registered target")
            target_auth = validate_private_file(Path(target.auth_path))
            target_provider = self.provider_factory(
                self.config.real_codex,
                codex_home=target_auth.parent,
            )
            expected_target = target_provider.observe()
            on_target = self._switch(before, target, expected=expected_target)
            restored = self._switch(on_target, source, expected=before)
            self.registry.record_switch_proof(source, target)
            return {
                "action": "switch_and_restore_verified",
                "source": source.name,
                "target": target.name,
                "restored_allowance": restored.public(),
            }

    def cycle(self) -> dict[str, Any]:
        with self.registry.locked():
            state = self.registry.read()
            policy = state["policy"]
            if policy.get("armed") is not True:
                return {"action": "not_armed"}
            current = self._live_provider().observe()
            if not current.exhausted:
                return {"action": "capacity_remains", "allowance": current.public()}
            if policy.get("use_banked_reset") is True and current.credits:
                reset = self._consume_one(state, current)
                if reset is not None:
                    return reset
            profiles = self.registry.profiles(state)
            candidates = self._eligible_profiles(profiles, current)
            if not candidates:
                return {"action": "no_eligible_profile", "allowance": current.public()}
            if all(
                profile.account_fingerprint != current.account_fingerprint
                for profile in profiles.values()
            ):
                raise ContinuityError(
                    "automatic switching requires the active account to remain registered"
                )
            target, target_allowance = candidates[0]
            switched = self._switch(current, target, expected=target_allowance)
            return {
                "action": "switched",
                "profile": target.name,
                "allowance": switched.public(),
            }

    def _consume_one(self, state: dict[str, Any], before: Allowance) -> dict[str, Any] | None:
        attempt_key = before.period_key
        existing = state["attempts"].get(attempt_key)
        provider = self._live_provider()
        if isinstance(existing, dict):
            if existing.get("status") in {"not_consumed", "verified"}:
                return None
            after = provider.observe()
            consumed = (
                after.account_fingerprint == existing.get("account_fingerprint")
                and len(after.credits) < existing.get("credit_count", 0)
                and all(
                    credit.fingerprint != existing.get("credit_fingerprint")
                    for credit in after.credits
                )
            )
            if consumed:
                existing["status"] = "verified"
                self.registry.write(state)
                return (
                    {"action": "reset_verified", "allowance": after.public()}
                    if after.remaining_percent > existing.get("remaining_percent", 0)
                    else None
                )
            raise ContinuityError("an unresolved reset attempt exists for this account period")
        credit = before.credits[0]
        idempotency_key = str(uuid.uuid4())
        state["attempts"][attempt_key] = {
            "status": "intent",
            "account_fingerprint": before.account_fingerprint,
            "credit_fingerprint": credit.fingerprint,
            "credit_count": len(before.credits),
            "remaining_percent": before.remaining_percent,
            "idempotency_fingerprint": hashlib.sha256(idempotency_key.encode()).hexdigest(),
        }
        self.registry.write(state)
        try:
            outcome = provider.consume_reset(credit.credit_id, idempotency_key)
        except AccountRpcError:
            state["attempts"][attempt_key]["status"] = "uncertain"
            self.registry.write(state)
            raise
        after = provider.observe()
        if (
            outcome in {"nothingToReset", "noCredit"}
            and after.account_fingerprint == before.account_fingerprint
            and after.exhausted
        ):
            state["attempts"][attempt_key]["status"] = "not_consumed"
            self.registry.write(state)
            return None
        consumed = (
            outcome in {"reset", "alreadyRedeemed"}
            and after.account_fingerprint == before.account_fingerprint
            and len(after.credits) < len(before.credits)
            and all(value.fingerprint != credit.fingerprint for value in after.credits)
        )
        state["attempts"][attempt_key]["status"] = "verified" if consumed else "uncertain"
        self.registry.write(state)
        if not consumed:
            raise ContinuityError("reset result could not be verified; no retry was attempted")
        return (
            {"action": "reset_consumed", "allowance": after.public()}
            if after.remaining_percent > before.remaining_percent
            else None
        )

    def _eligible_profiles(
        self, profiles: dict[str, Profile], current: Allowance
    ) -> list[tuple[Profile, Allowance]]:
        candidates: list[tuple[Profile, Allowance]] = []
        for profile in profiles.values():
            if profile.account_fingerprint == current.account_fingerprint:
                continue
            auth = validate_private_file(Path(profile.auth_path))
            provider = self.provider_factory(self.config.real_codex, codex_home=auth.parent)
            allowance = provider.observe()
            if (
                allowance.account_fingerprint == profile.account_fingerprint
                and not allowance.exhausted
            ):
                candidates.append((profile, allowance))
        candidates.sort(key=lambda value: (-value[1].remaining_percent, value[0].name))
        return candidates

    def _switch(
        self,
        before: Allowance,
        target: Profile,
        *,
        expected: Allowance | None = None,
    ) -> Allowance:
        reopen_app = self.desktop.quiesce(allow_restart=self.restart_desktop)
        identity_safe = True
        try:
            live = validate_private_file(self.live_auth_path)
            target_path = validate_private_file(Path(target.auth_path))
            preimage = live.read_bytes()
            target_bytes = target_path.read_bytes()
            if auth_fingerprint(live) != before.account_fingerprint:
                raise ContinuityError("live account changed before mutation")
            if auth_fingerprint(target_path) != target.account_fingerprint:
                raise ContinuityError("target account changed before mutation")
            identity_safe = False
            atomic_write(live, target_bytes)
            after = self._live_provider().observe()
            if after.account_fingerprint != target.account_fingerprint:
                raise ContinuityError("target identity verification failed")
            if expected and (
                after.resets_at != expected.resets_at or after.used_percent != expected.used_percent
            ):
                raise ContinuityError("target allowance changed during mutation")
            identity_safe = True
            return after
        except Exception as error:
            if identity_safe:
                raise
            atomic_write(live, preimage)
            restored = self._live_provider().observe()
            if restored.account_fingerprint != before.account_fingerprint:
                raise ContinuityError(
                    "target failed and source restoration could not be proved"
                ) from error
            identity_safe = True
            raise
        finally:
            if reopen_app and identity_safe:
                self.desktop.reopen(reopen_app)

    def _live_provider(self) -> Provider:
        return self.provider_factory(self.config.real_codex)
