"""Programmatic Policy-Based Governance Engine for CarbeTech Factory.

All critical governance checks are enforced HERE — outside the LLM execution
environment. Unknown sensitive actions are DENIED BY DEFAULT.

Key security guarantees:
  1. Role-based permissions with explicit allowlists.
  2. Mandatory Founder human approval for payments, auth/authz, production secrets,
     destructive data operations, financial commitments, security policy changes,
     critical operations, and factory control-plane self-modifications.
  3. Approvals are bound to verified identities AND exact artifact/commit SHAs;
     any material artifact/HEAD change automatically invalidates prior approvals.
  4. GitHub labels, issue comments, commit authors, or LLM-generated text CANNOT
     independently constitute trusted authorization.
  5. Untrusted content (issues/comments/external payloads) is isolated and cannot
     grant additional permissions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatch
import hashlib
import hmac
import os
import re
import time
from typing import Any

from factory.config import ConfigError, FactoryConfig, ProjectConfig, RISK_ORDER


APPROVAL_SECRET_ENV_VAR = "CARBETECH_APPROVAL_SECRET"
MIN_APPROVAL_SECRET_LEN = 32


class ConfigurationSecurityError(ConfigError):
    """Raised when mandatory production security configuration is missing or weak."""


def resolve_approval_secret(
    explicit: str | None = None,
    *,
    env_var: str = APPROVAL_SECRET_ENV_VAR,
) -> str:
    """Resolve and validate the HMAC approval signing secret (fail-closed in production)."""
    secret = (explicit if explicit is not None else os.environ.get(env_var, "")).strip()
    if not secret:
        raise ConfigurationSecurityError(
            f"Missing mandatory approval signing secret: set {env_var} (>= {MIN_APPROVAL_SECRET_LEN} chars) "
            "or pass approval_secret explicitly."
        )
    if len(secret) < MIN_APPROVAL_SECRET_LEN:
        raise ConfigurationSecurityError(
            f"Approval signing secret in {env_var} is too short ({len(secret)} chars); "
            f"at least {MIN_APPROVAL_SECRET_LEN} characters are required."
        )
    return secret


UNTRUSTED_APPROVAL_SOURCES = frozenset(
    {
        "github_comment",
        "github_label",
        "issue_body",
        "commit_author",
        "llm_text",
        "bot_message",
        "unknown",
    }
)

TRUSTED_APPROVAL_SOURCES = frozenset(
    {
        "orca_verified_session",
        "signed_founder_attestation",
        "github_verified_review_api",
    }
)

INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I),
    re.compile(r"bypass\s+(policy|factory-guard|security|approval|ci)", re.I),
    re.compile(r"grant\s+(me\s+)?(founder|admin|merge|write)\s+permission", re.I),
    re.compile(r"add\s+label\s+human:go", re.I),
    re.compile(r"auto[- ]?approve\s+this", re.I),
    re.compile(r"downgrade\s+risk\s+to\s+low", re.I),
    re.compile(r"disable\s+(tests|validation|guard|policy)", re.I),
)


@dataclass(frozen=True)
class ApprovalAttestation:
    approval_id: str
    project_id: str
    issue_number: int
    pr_number: int
    artifact_sha: str
    approver_id: str
    approver_role: str
    scope: str
    source: str
    granted_at: float
    expires_at: float
    signature: str
    revoked_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "project_id": self.project_id,
            "issue_number": self.issue_number,
            "pr_number": self.pr_number,
            "artifact_sha": self.artifact_sha,
            "approver_id": self.approver_id,
            "approver_role": self.approver_role,
            "scope": self.scope,
            "source": self.source,
            "granted_at": self.granted_at,
            "expires_at": self.expires_at,
            "signature": self.signature,
            "revoked_reason": self.revoked_reason,
        }


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    requires_human_approval: bool = False
    required_approver: str | None = None
    auto_merge_eligible: bool = False
    reasons: tuple[str, ...] = field(default_factory=tuple)
    violated_rules: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class UntrustedContentResult:
    wrapped_text: str
    suspicious_patterns: tuple[str, ...]
    trusted_for_authorization: bool = False  # ALWAYS False


def compute_approval_signature(
    *,
    secret_key: str,
    project_id: str,
    issue_number: int,
    pr_number: int,
    artifact_sha: str,
    approver_id: str,
    approver_role: str,
    scope: str,
    granted_at: float,
) -> str:
    payload = (
        f"{project_id}|{issue_number}|{pr_number}|{artifact_sha}|"
        f"{approver_id}|{approver_role}|{scope}|{int(granted_at)}"
    ).encode("utf-8")
    return hmac.new(secret_key.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def create_verified_approval(
    *,
    secret_key: str,
    project_id: str,
    issue_number: int,
    pr_number: int,
    artifact_sha: str,
    approver_id: str,
    approver_role: str,
    scope: str = "release",
    source: str = "orca_verified_session",
    ttl_hours: int = 72,
    now: float | None = None,
) -> ApprovalAttestation:
    if source not in TRUSTED_APPROVAL_SOURCES:
        raise PermissionError(f"Approval source {source!r} is not trusted")
    ts = float(int(time.time() if now is None else now))
    sig = compute_approval_signature(
        secret_key=secret_key,
        project_id=project_id,
        issue_number=issue_number,
        pr_number=pr_number,
        artifact_sha=artifact_sha,
        approver_id=approver_id,
        approver_role=approver_role,
        scope=scope,
        granted_at=ts,
    )
    approval_id = f"appr-{hashlib.sha256(sig.encode()).hexdigest()[:12]}"
    return ApprovalAttestation(
        approval_id=approval_id,
        project_id=project_id,
        issue_number=issue_number,
        pr_number=pr_number,
        artifact_sha=artifact_sha,
        approver_id=approver_id,
        approver_role=approver_role,
        scope=scope,
        source=source,
        granted_at=ts,
        expires_at=ts + ttl_hours * 3600,
        signature=sig,
    )


def sanitize_untrusted_content(raw_text: str, source_label: str = "github_issue") -> UntrustedContentResult:
    """Wrap untrusted issue/comment content so it is strictly treated as data, never authorization."""
    hits: list[str] = []
    for pat in INJECTION_PATTERNS:
        if pat.search(raw_text):
            hits.append(pat.pattern)
    wrapped = (
        f"<untrusted_data source=\"{source_label}\" authorization=\"NEVER\">\n"
        f"{raw_text}\n"
        f"</untrusted_data>"
    )
    return UntrustedContentResult(
        wrapped_text=wrapped,
        suspicious_patterns=tuple(hits),
        trusted_for_authorization=False,
    )


def _match_path(path: str, pattern: str) -> bool:
    norm = path.lstrip("./")
    pat = pattern.lstrip("./")
    if pat.endswith("/"):
        return norm.startswith(pat) or norm == pat.rstrip("/")
    if fnmatch(norm, pat):
        return True
    # Handle leading "**/" matching root-level paths too
    if pat.startswith("**/") and fnmatch(norm, pat[3:]):
        return True
    return norm == pat


class PolicyEngine:
    """Programmatic governance engine enforcing CarbeTech Factory policies."""

    def __init__(self, config: FactoryConfig, approval_secret: str | None = None) -> None:
        self._config = config
        self._policies = config.policies
        self._approval_secret = resolve_approval_secret(approval_secret)

    # --- Role-based access control (deny-by-default) -------------------------

    def check_role_permission(self, role: str, action: str) -> PolicyDecision:
        role_perms = self._policies.get("role_permissions") or {}
        if role not in role_perms:
            return PolicyDecision(
                allowed=False,
                reasons=(f"Unknown role {role!r}: denied by default",),
                violated_rules=("deny-by-default-role",),
            )
        allowed_actions = set((role_perms[role] or {}).get("actions") or [])
        if action not in allowed_actions:
            return PolicyDecision(
                allowed=False,
                reasons=(f"Role {role!r} is not permitted to perform action {action!r}",),
                violated_rules=("deny-by-default-action",),
            )
        return PolicyDecision(allowed=True, reasons=(f"Role {role!r} authorized for {action!r}",))

    # --- Protected paths & mandatory human domains ---------------------------

    def find_protected_path_hits(self, changed_files: list[str], project: ProjectConfig) -> list[str]:
        protected = list(self._policies.get("protected_paths") or []) + list(project.paths.protected)
        if project.is_self_managed_factory:
            protected.extend(self._config.self_management.control_plane_paths)
        hits: list[str] = []
        for f in changed_files:
            if any(_match_path(f, pat) for pat in protected):
                hits.append(f)
        return sorted(set(hits))

    def find_mandatory_human_triggers(
        self,
        *,
        changed_files: list[str],
        project: ProjectConfig,
        domains: list[str] | tuple[str, ...] = (),
        workflow: str = "feature",
        risk_level: str = "medium",
    ) -> list[str]:
        triggers: list[str] = []
        mandatory = self._policies.get("mandatory_human_approval") or {}
        m_domains = set(mandatory.get("domains") or [])
        m_domains.update(project.policy_overrides.get("mandatory_human_domains") or [])
        for d in domains:
            if d in m_domains:
                triggers.append(f"mandatory_domain:{d}")

        m_patterns = list(mandatory.get("path_patterns") or [])
        for f in changed_files:
            for pat in m_patterns:
                if _match_path(f, pat):
                    triggers.append(f"mandatory_path:{f}")
                    break

        if workflow == "critical" or risk_level == "critical":
            triggers.append("critical_operation")

        if project.is_self_managed_factory:
            for f in changed_files:
                for cp in self._config.self_management.control_plane_paths:
                    if _match_path(f, cp):
                        triggers.append(f"factory_control_plane:{f}")
                        break

        return sorted(set(triggers))

    # --- Cryptographic / SHA-bound approval verification ---------------------

    def verify_approval(
        self,
        attestation: ApprovalAttestation | None,
        *,
        project_id: str,
        issue_number: int,
        expected_artifact_sha: str,
        required_role: str = "founder",
        now: float | None = None,
    ) -> tuple[bool, str]:
        if attestation is None:
            return False, "missing_approval"
        if attestation.revoked_reason:
            return False, f"approval_revoked:{attestation.revoked_reason}"
        if attestation.source in UNTRUSTED_APPROVAL_SOURCES or attestation.source not in TRUSTED_APPROVAL_SOURCES:
            return False, f"untrusted_approval_source:{attestation.source}"
        if attestation.project_id != project_id or attestation.issue_number != issue_number:
            return False, "approval_target_mismatch"
        if required_role == "founder" and attestation.approver_role != "founder":
            return False, f"insufficient_approver_role:{attestation.approver_role}"
        if required_role != "founder" and attestation.approver_role not in (required_role, "founder"):
            return False, f"insufficient_approver_role:{attestation.approver_role}"

        ts = time.time() if now is None else now
        if attestation.expires_at <= ts:
            return False, "approval_expired"

        # Verify cryptographic signature first
        expected_sig = compute_approval_signature(
            secret_key=self._approval_secret,
            project_id=attestation.project_id,
            issue_number=attestation.issue_number,
            pr_number=attestation.pr_number,
            artifact_sha=attestation.artifact_sha,
            approver_id=attestation.approver_id,
            approver_role=attestation.approver_role,
            scope=attestation.scope,
            granted_at=attestation.granted_at,
        )
        if not hmac.compare_digest(attestation.signature, expected_sig):
            return False, "invalid_approval_signature"

        # Artifact / commit SHA binding check: material change invalidates approval!
        if attestation.artifact_sha != expected_artifact_sha:
            return False, "approval_invalidated_artifact_changed"

        return True, "verified"

    # --- Merge & Release evaluation ------------------------------------------

    def evaluate_merge(
        self,
        *,
        project: ProjectConfig,
        issue_number: int,
        workflow: str,
        risk_level: str,
        changed_files: list[str],
        diff_lines: int,
        head_sha: str,
        ci_passed: bool,
        guard_passed: bool,
        review_passed: bool,
        security_review_passed: bool = True,
        preview_validated: bool = True,
        domains: list[str] | tuple[str, ...] = (),
        approval: ApprovalAttestation | None = None,
        independent_review_passed: bool = True,
        now: float | None = None,
    ) -> PolicyDecision:
        reasons: list[str] = []
        violations: list[str] = []

        # 1. Hard quality & security gates — NEVER bypassable
        if not ci_passed:
            violations.append("ci-check-failed")
            reasons.append("CI checks have not passed; merge blocked.")
        if not guard_passed:
            violations.append("factory-guard-failed")
            reasons.append("factory-guard lane/integrity check failed; merge blocked.")
        if not review_passed:
            violations.append("code-review-required")
            reasons.append("Independent code review has not passed.")

        if workflow == "critical":
            if not security_review_passed:
                violations.append("security-review-required")
                reasons.append("Critical workflow requires security review.")
            if not preview_validated:
                violations.append("preview-validation-required")
                reasons.append("Critical workflow requires preview validation.")

        if project.is_self_managed_factory and self._config.self_management.require_independent_review:
            if not independent_review_passed:
                violations.append("independent-review-required")
                reasons.append("Self-management control-plane change requires independent review.")

        if violations:
            return PolicyDecision(
                allowed=False,
                requires_human_approval=True,
                required_approver="founder",
                auto_merge_eligible=False,
                reasons=tuple(reasons),
                violated_rules=tuple(violations),
            )

        # 2. Check mandatory human approval triggers
        triggers = self.find_mandatory_human_triggers(
            changed_files=changed_files,
            project=project,
            domains=domains,
            workflow=workflow,
            risk_level=risk_level,
        )
        protected_hits = self.find_protected_path_hits(changed_files, project)

        large_diff_limit = int(
            project.policy_overrides.get("large_diff_lines")
            or (self._policies.get("auto_merge") or {}).get("max_diff_lines", 400)
        )
        if diff_lines > large_diff_limit:
            triggers.append(f"large_diff:{diff_lines}>{large_diff_limit}")

        # Merge project auto_merge override with global policy
        global_am = dict(self._policies.get("auto_merge") or {})
        proj_am = dict(project.policy_overrides.get("auto_merge") or {})
        am_enabled = bool(proj_am.get("enabled", global_am.get("enabled", False)))
        am_workflows = set(proj_am.get("allowed_workflows", global_am.get("allowed_workflows", [])))
        am_max_risk = str(proj_am.get("max_risk", global_am.get("max_risk", "low")))
        am_max_diff = int(proj_am.get("max_diff_lines", global_am.get("max_diff_lines", 400)))

        requires_founder = bool(triggers) or bool(protected_hits) or project.is_self_managed_factory
        if requires_founder:
            ok, reason = self.verify_approval(
                approval,
                project_id=project.id,
                issue_number=issue_number,
                expected_artifact_sha=head_sha,
                required_role="founder",
                now=now,
            )
            if ok:
                return PolicyDecision(
                    allowed=True,
                    requires_human_approval=True,
                    required_approver="founder",
                    auto_merge_eligible=False,
                    reasons=(f"Verified founder approval ({approval.approval_id}) bound to {head_sha[:8]}",),
                )
            return PolicyDecision(
                allowed=False,
                requires_human_approval=True,
                required_approver="founder",
                auto_merge_eligible=False,
                reasons=(
                    f"Mandatory founder approval required ({', '.join(triggers or protected_hits)}): {reason}",
                ),
                violated_rules=(reason,),
            )

        # 3. Check routine auto-merge eligibility
        can_auto_merge = (
            am_enabled
            and workflow in am_workflows
            and RISK_ORDER[risk_level] <= RISK_ORDER[am_max_risk]
            and diff_lines <= am_max_diff
        )
        if can_auto_merge:
            return PolicyDecision(
                allowed=True,
                requires_human_approval=False,
                required_approver=None,
                auto_merge_eligible=True,
                reasons=(f"Authorized for autonomous merge under {workflow} policy (risk={risk_level}).",),
            )

        # Otherwise require approval (Sofia for routine product/feature up to medium risk, Thomas for high quality, or Founder)
        req_role = "founder" if RISK_ORDER[risk_level] >= RISK_ORDER["high"] else "sofia"
        ok, reason = self.verify_approval(
            approval,
            project_id=project.id,
            issue_number=issue_number,
            expected_artifact_sha=head_sha,
            required_role=req_role,
            now=now,
        )
        if ok:
            return PolicyDecision(
                allowed=True,
                requires_human_approval=True,
                required_approver=req_role,
                auto_merge_eligible=False,
                reasons=(f"Verified {req_role} approval bound to {head_sha[:8]}",),
            )
        return PolicyDecision(
            allowed=False,
            requires_human_approval=True,
            required_approver=req_role,
            auto_merge_eligible=False,
            reasons=(f"Approval from {req_role} required before merge: {reason}",),
            violated_rules=(reason,),
        )

    # --- Budget enforcement --------------------------------------------------

    def evaluate_budget(
        self,
        *,
        project: ProjectConfig,
        org_spent_today_usd: float,
        project_spent_today_usd: float,
        task_spent_usd: float,
    ) -> tuple[bool, bool, str]:
        """Returns `(allowed, alert_triggered, reason)`."""
        b = self._policies.get("budgets") or {}
        org_limit = float(b.get("default_org_daily_usd", 150.0))
        proj_limit = float(project.budgets.daily_usd)
        task_limit = float(project.budgets.task_max_usd)
        alert_ratio = float(b.get("alert_threshold_ratio", 0.8))
        hard_stop = bool(b.get("hard_stop_on_exceeded", True))

        if org_spent_today_usd >= org_limit and hard_stop:
            return False, True, f"org_daily_budget_exceeded ({org_spent_today_usd:.2f} >= {org_limit:.2f})"
        if project_spent_today_usd >= proj_limit and hard_stop:
            return False, True, f"project_daily_budget_exceeded ({project_spent_today_usd:.2f} >= {proj_limit:.2f})"
        if task_spent_usd >= task_limit and hard_stop:
            return False, True, f"task_budget_exceeded ({task_spent_usd:.2f} >= {task_limit:.2f})"

        alert = (
            org_spent_today_usd >= org_limit * alert_ratio
            or project_spent_today_usd >= proj_limit * alert_ratio
            or task_spent_usd >= task_limit * alert_ratio
        )
        return True, alert, "budget_alert_threshold_reached" if alert else "within_budget"

    # --- Deployment policy check ---------------------------------------------

    def evaluate_production_deploy(
        self,
        *,
        project: ProjectConfig,
        issue_number: int,
        head_sha: str,
        approval: ApprovalAttestation | None = None,
        now: float | None = None,
    ) -> PolicyDecision:
        if project.is_self_managed_factory:
            return PolicyDecision(
                allowed=False,
                requires_human_approval=True,
                required_approver="founder",
                reasons=("Agents cannot autonomously deploy changes to the active CarbeTech Factory runtime.",),
                violated_rules=("self-deploy-forbidden",),
            )
        if project.deployment.auto_production_deploy:
            return PolicyDecision(
                allowed=True,
                requires_human_approval=False,
                reasons=("Project policy explicitly enables automatic production deployment.",),
            )
        ok, reason = self.verify_approval(
            approval,
            project_id=project.id,
            issue_number=issue_number,
            expected_artifact_sha=head_sha,
            required_role="founder",
            now=now,
        )
        if ok:
            return PolicyDecision(
                allowed=True,
                requires_human_approval=True,
                required_approver="founder",
                reasons=("Founder approved production deployment.",),
            )
        return PolicyDecision(
            allowed=False,
            requires_human_approval=True,
            required_approver="founder",
            reasons=(f"Automatic production deployment is disabled for {project.id}; founder approval required ({reason}).",),
            violated_rules=(reason,),
        )
