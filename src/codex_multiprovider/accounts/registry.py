from __future__ import annotations

import fcntl
import os
import re
from pathlib import Path
from typing import Any, BinaryIO

from ..paths import accounts_root
from ..security import (
    SecurityError,
    atomic_json,
    ensure_private_directory,
    read_json,
    validate_private_file,
)
from .model import Profile
from .rpc import auth_fingerprint

NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


class RegistryError(RuntimeError):
    pass


class Registry:
    SCHEMA = 1

    def __init__(self, root: Path | None = None) -> None:
        self.root = ensure_private_directory(root or accounts_root())
        self.path = self.root / "state.json"
        self.lock_path = self.root / "state.lock"

    def locked(self) -> BinaryIO:
        handle = self.lock_path.open("a+b")
        os.chmod(self.lock_path, 0o600)
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        return handle

    def read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "schema": self.SCHEMA,
                "profiles": {},
                "policy": {"armed": False, "use_banked_reset": False},
                "attempts": {},
                "verified_profiles": [],
            }
        value = read_json(self.path)
        if (
            value.get("schema") != self.SCHEMA
            or not isinstance(value.get("profiles"), dict)
            or not isinstance(value.get("policy"), dict)
            or not isinstance(value.get("attempts"), dict)
            or not isinstance(value.get("verified_profiles"), list)
        ):
            raise SecurityError("unsupported account-continuity schema")
        return value

    def write(self, value: dict[str, Any]) -> None:
        atomic_json(self.path, value)

    def profiles(self, state: dict[str, Any] | None = None) -> dict[str, Profile]:
        values = (state or self.read())["profiles"]
        result: dict[str, Profile] = {}
        for name, value in values.items():
            if not isinstance(value, dict):
                raise RegistryError("profile state is invalid")
            auth_path = value.get("auth_path")
            account = value.get("account_fingerprint")
            if (
                not isinstance(name, str)
                or not NAME.fullmatch(name)
                or not isinstance(auth_path, str)
                or not isinstance(account, str)
            ):
                raise RegistryError("profile state is invalid")
            result[name] = Profile(name, auth_path, account)
        return result

    def register(self, name: str, auth_path: Path) -> Profile:
        if not NAME.fullmatch(name):
            raise RegistryError("profile name must match [a-z][a-z0-9-]{0,31}")
        resolved = validate_private_file(auth_path)
        if resolved.name != "auth.json":
            raise RegistryError(
                "profile credential must be named auth.json in an isolated Codex home"
            )
        fingerprint = auth_fingerprint(resolved)
        profile = Profile(name, str(resolved), fingerprint)
        with self.locked():
            state = self.read()
            profiles = self.profiles(state)
            duplicate = next(
                (value for value in profiles.values() if value.account_fingerprint == fingerprint),
                None,
            )
            if duplicate and duplicate.name != name:
                raise RegistryError("this account identity is already registered")
            state["profiles"][name] = profile.__dict__
            registered = {value.account_fingerprint for value in self.profiles(state).values()}
            state["verified_profiles"] = sorted(
                value
                for value in state["verified_profiles"]
                if isinstance(value, str) and value in registered
            )
            state["policy"] = {"armed": False, "use_banked_reset": False}
            self.write(state)
        return profile

    def arm(self, *, use_banked_reset: bool) -> dict[str, bool]:
        with self.locked():
            state = self.read()
            profiles = self.profiles(state)
            if len(profiles) < 2 and not use_banked_reset:
                raise RegistryError("automatic continuity needs two profiles or banked-reset use")
            if len(profiles) >= 2:
                registered = {profile.account_fingerprint for profile in profiles.values()}
                verified = {value for value in state["verified_profiles"] if isinstance(value, str)}
                if not registered.issubset(verified):
                    raise RegistryError(
                        "prove switch-and-restore for every registered profile before arming"
                    )
            state["policy"] = {"armed": True, "use_banked_reset": use_banked_reset}
            self.write(state)
            return dict(state["policy"])

    def record_switch_proof(self, source: Profile, target: Profile) -> None:
        state = self.read()
        profiles = self.profiles(state)
        registered = {profile.account_fingerprint for profile in profiles.values()}
        if (
            source.account_fingerprint not in registered
            or target.account_fingerprint not in registered
        ):
            raise RegistryError("switch proof identities must remain registered")
        verified = {value for value in state["verified_profiles"] if isinstance(value, str)}
        verified.update({source.account_fingerprint, target.account_fingerprint})
        state["verified_profiles"] = sorted(verified)
        self.write(state)

    def disarm(self) -> dict[str, bool]:
        with self.locked():
            state = self.read()
            state["policy"] = {"armed": False, "use_banked_reset": False}
            self.write(state)
            return dict(state["policy"])
