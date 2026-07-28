from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ResetCredit:
    credit_id: str
    fingerprint: str


@dataclass(frozen=True)
class Allowance:
    account_fingerprint: str
    plan_type: str
    used_percent: int
    resets_at: int
    credits: tuple[ResetCredit, ...]

    @property
    def remaining_percent(self) -> int:
        return 100 - self.used_percent

    @property
    def exhausted(self) -> bool:
        return self.used_percent >= 100

    @property
    def period_key(self) -> str:
        return f"{self.account_fingerprint}:{self.resets_at // 60}"

    def public(self) -> dict[str, object]:
        return {
            "account_fingerprint": self.account_fingerprint,
            "plan_type": self.plan_type,
            "used_percent": self.used_percent,
            "remaining_percent": self.remaining_percent,
            "resets_at": self.resets_at,
            "available_reset_count": len(self.credits),
            "exhausted": self.exhausted,
        }


@dataclass(frozen=True)
class Profile:
    name: str
    auth_path: str
    account_fingerprint: str

    def public(self) -> dict[str, str]:
        return {"name": self.name, "account_fingerprint": self.account_fingerprint}
