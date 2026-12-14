"""Organizational leadership, delegated authority, and worker pool model for CarbeTech Factory.

Distinguishes persistent organizational leadership roles (Kevin, Alexandra, Sofia, Thomas)
from ephemeral, on-demand isolated execution workers. Leadership identities represent
persistent responsibilities and delegated authority — NOT permanently running LLM daemons.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from factory.config import FactoryConfig, RISK_ORDER


EXECUTION_WORKER_ROLES = (
    "discovery",
    "spec",
    "spec-review",
    "tests",
    "dev",
    "review",
    "security-review",
    "visual-review",
    "gatekeeper",
    "release",
    "ops",
)


@dataclass(frozen=True)
class LeadershipRole:
    id: str
    name: str
    role: str
    responsibilities: tuple[str, ...]
    approval_scopes: tuple[str, ...]
    can_bypass_security_policy: bool = False
    independent_from_dev: bool = True
    max_auto_approve_risk: str = "medium"
    soul_path: str = ""


class Organization:
    """Encapsulates CarbeTech Factory's organizational structure and delegated authority."""

    def __init__(self, config: FactoryConfig) -> None:
        self._config = config
        self.id = str(config.organization["id"])
        self.name = str(config.organization["name"])
        self.leaders: dict[str, LeadershipRole] = {}
        for key, raw in config.leadership.items():
            leader = LeadershipRole(
                id=str(raw["id"]),
                name=str(raw["name"]),
                role=str(raw["role"]),
                responsibilities=tuple(str(r) for r in (raw.get("responsibilities") or [])),
                approval_scopes=tuple(str(s) for s in (raw.get("approval_scopes") or [])),
                can_bypass_security_policy=bool(raw.get("can_bypass_security_policy", False))
                if raw["role"] != "founder"
                else False,
                independent_from_dev=bool(raw.get("independent_from_dev", True)),
                max_auto_approve_risk=str(raw.get("max_auto_approve_risk", "critical" if raw["role"] == "founder" else "medium")),
                soul_path=str(raw.get("soul_path") or ""),
            )
            self.leaders[leader.id] = leader

    @property
    def founder(self) -> LeadershipRole:
        for l in self.leaders.values():
            if l.role == "founder":
                return l
        raise KeyError("Founder role missing from organization config")

    @property
    def alexandra(self) -> LeadershipRole:
        return self.leaders["alexandra"]

    @property
    def sofia(self) -> LeadershipRole:
        return self.leaders["sofia"]

    @property
    def thomas(self) -> LeadershipRole:
        return self.leaders["thomas"]

    def get_leader(self, leader_id: str) -> LeadershipRole | None:
        return self.leaders.get(leader_id)

    def can_leader_approve(
        self,
        *,
        leader_id: str,
        scope: str,
        risk_level: str,
        touches_mandatory_security: bool = False,
    ) -> tuple[bool, str]:
        """Evaluate whether a leadership role has delegated authority for a decision."""
        leader = self.get_leader(leader_id)
        if leader is None:
            return False, f"unknown_leader:{leader_id}"

        if leader.role == "founder":
            return True, "founder_authority"

        if touches_mandatory_security:
            return False, f"{leader.name} cannot bypass mandatory security/founder policy"

        if "*" not in leader.approval_scopes and scope not in leader.approval_scopes:
            return False, f"{leader.name} lacks delegated scope {scope!r}"

        if RISK_ORDER[risk_level] > RISK_ORDER[leader.max_auto_approve_risk]:
            return False, f"risk {risk_level!r} exceeds {leader.name}'s delegated ceiling ({leader.max_auto_approve_risk!r})"

        return True, f"delegated_authority:{leader.id}"

    def is_independent_from_dev(self, role: str) -> bool:
        """Thomas and review roles must remain strictly independent from dev implementation."""
        if role in ("thomas", "review", "security-review", "spec-review", "tests"):
            return True
        leader = self.get_leader(role)
        return bool(leader and leader.independent_from_dev)

    def list_worker_roles(self) -> tuple[str, ...]:
        return EXECUTION_WORKER_ROLES

    def summary(self) -> dict[str, Any]:
        return {
            "organization": self.name,
            "leadership": {
                k: {
                    "name": v.name,
                    "role": v.role,
                    "approval_scopes": list(v.approval_scopes),
                    "can_bypass_security_policy": v.can_bypass_security_policy,
                }
                for k, v in self.leaders.items()
            },
            "worker_pool_roles": list(EXECUTION_WORKER_ROLES),
        }
