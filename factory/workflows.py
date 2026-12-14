"""Declarative workflow engine for CarbeTech Factory.

Supports Fast Track, Bug Fix, Feature, Critical, and Incident workflows.
Workflow selection is policy-governed; agents may escalate risk levels
monotonically but may never unilaterally downgrade a task's risk classification.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from factory.config import FactoryConfig, ProjectConfig, RISK_ORDER, VALID_RISK_LEVELS


class WorkflowError(ValueError):
    """Raised on invalid workflow definition, selection, or transition."""


class RiskDowngradeError(PermissionError):
    """Raised when an agent attempts to downgrade a task's risk classification."""


@dataclass(frozen=True)
class WorkflowStage:
    id: str
    role: str
    label: str
    next_stage: str
    on_failure: str = "blocked"
    on_reject: str | None = None
    max_loops: int = 2
    requires_approval: str | None = None


@dataclass(frozen=True)
class WorkflowSelection:
    workflow: str
    risk_level: str
    reason: str
    initial_stage: str
    stages: tuple[WorkflowStage, ...]


def max_risk(a: str, b: str) -> str:
    if a not in RISK_ORDER or b not in RISK_ORDER:
        raise WorkflowError(f"Unknown risk level: {a!r} or {b!r}")
    return a if RISK_ORDER[a] >= RISK_ORDER[b] else b


def escalate_risk(current_risk: str, proposed_risk: str, *, actor_role: str) -> str:
    """Allow monotonic risk escalation; block unilateral downgrade by agents."""
    if current_risk not in RISK_ORDER or proposed_risk not in RISK_ORDER:
        raise WorkflowError(f"Invalid risk level: {current_risk!r} -> {proposed_risk!r}")
    if RISK_ORDER[proposed_risk] < RISK_ORDER[current_risk]:
        if actor_role != "founder":
            raise RiskDowngradeError(
                f"Role {actor_role!r} cannot downgrade risk from {current_risk!r} to {proposed_risk!r}; "
                "only the founder may downgrade risk classification."
            )
    return proposed_risk


class WorkflowEngine:
    """Evaluates workflow selection rules and stage transitions."""

    def __init__(self, config: FactoryConfig) -> None:
        self._config = config
        self._wf_data = config.workflows
        self._workflows: dict[str, dict[str, Any]] = dict(self._wf_data.get("workflows") or {})
        self._selection_rules: list[dict[str, Any]] = list(self._wf_data.get("selection_rules") or [])

    def list_workflows(self) -> list[str]:
        return list(self._workflows.keys())

    def get_workflow(self, name: str) -> dict[str, Any]:
        if name not in self._workflows:
            raise WorkflowError(f"Unknown workflow: {name!r}")
        return self._workflows[name]

    def get_stages(self, name: str) -> tuple[WorkflowStage, ...]:
        wf = self.get_workflow(name)
        stages = []
        for s in wf["stages"]:
            stages.append(
                WorkflowStage(
                    id=s["id"],
                    role=s["role"],
                    label=s["label"],
                    next_stage=s["next"],
                    on_failure=s.get("on_failure", "blocked"),
                    on_reject=s.get("on_reject"),
                    max_loops=int(s.get("max_loops", 2)),
                    requires_approval=s.get("requires_approval"),
                )
            )
        return tuple(stages)

    def get_stage(self, workflow_name: str, stage_id: str) -> WorkflowStage:
        for stage in self.get_stages(workflow_name):
            if stage.id == stage_id:
                return stage
        raise WorkflowError(f"Workflow {workflow_name!r} has no stage {stage_id!r}")

    def stage_labels_for(self, workflow_name: str, stage_id: str) -> list[str]:
        """Return the GitHub labels representing a workflow stage (canonical + legacy label)."""
        stage = self.get_stage(workflow_name, stage_id)
        labels = [f"factory:stage:{stage.id}"]
        if stage.label and stage.label not in labels:
            labels.append(stage.label)
        return labels

    def all_stage_labels(self, workflow_name: str) -> list[str]:
        """Return all stage labels used by a workflow so transitions can clear previous ones cleanly."""
        labels: list[str] = []
        for stage in self.get_stages(workflow_name):
            for lbl in (f"factory:stage:{stage.id}", stage.label):
                if lbl and lbl not in labels:
                    labels.append(lbl)
        return labels

    def resolve_stage_from_labels(self, workflow_name: str, labels: list[str] | tuple[str, ...]) -> str | None:
        """Resolve the current workflow stage strictly from GitHub issue labels.

        Checks exact `factory:stage:<stage_id>` labels first (unambiguous across all
        workflows), then falls back to matching each stage's configured `label`.
        """
        stages = self.get_stages(workflow_name)
        valid_ids = {s.id for s in stages}
        label_set = {l.strip() for l in labels}

        for lbl in labels:
            if lbl.startswith("factory:stage:"):
                candidate = lbl[len("factory:stage:") :].strip()
                if candidate in valid_ids:
                    return candidate

        for stage in stages:
            if stage.label in label_set:
                return stage.id
        return None

    def select_workflow(
        self,
        *,
        project: ProjectConfig,
        issue_type: str = "",
        labels: list[str] | tuple[str, ...] = (),
        declared_risk: str = "low",
        sensitive_domains: list[str] | tuple[str, ...] = (),
        touched_paths: list[str] | tuple[str, ...] = (),
    ) -> WorkflowSelection:
        """Select a workflow deterministically according to policy and project rules."""
        if declared_risk not in VALID_RISK_LEVELS:
            raise WorkflowError(f"Unknown declared risk level: {declared_risk!r}")

        norm_type = issue_type.strip().lower()
        norm_labels = {lbl.strip().lower() for lbl in labels}
        norm_domains = {d.strip().lower() for d in sensitive_domains}

        # Policy override: sensitive domains, mandatory human path patterns, or
        # factory control-plane paths ALWAYS elevate risk to critical.
        effective_risk = declared_risk
        mandatory = self._config.policies.get("mandatory_human_approval") or {}
        mandatory_domains = {d.lower() for d in (mandatory.get("domains") or [])}
        if norm_domains & mandatory_domains:
            effective_risk = "critical"

        if project.is_self_managed_factory:
            for path in touched_paths:
                for cp in self._config.self_management.control_plane_paths:
                    if path == cp.rstrip("/") or path.startswith(cp):
                        norm_domains.add("factory_control_plane")
                        effective_risk = "critical"

        # Match declarative selection rules in order
        selected_name: str | None = None
        selected_reason = ""
        for rule in self._selection_rules:
            match = rule.get("match") or {}
            if match.get("default"):
                selected_name = rule["workflow"]
                selected_reason = f"matched default rule {rule['id']}"
                effective_risk = max_risk(effective_risk, rule.get("min_risk", "low"))
                break

            rule_types = {t.lower() for t in (match.get("issue_types") or [])}
            rule_labels = {l.lower() for l in (match.get("labels_any") or [])}
            rule_domains = {d.lower() for d in (match.get("sensitive_domains_any") or [])}
            rule_max_risk = match.get("max_risk")

            matched = (
                (norm_type and norm_type in rule_types)
                or bool(norm_labels & rule_labels)
                or bool(norm_domains & rule_domains)
            )
            if matched:
                if rule_max_risk and RISK_ORDER[effective_risk] > RISK_ORDER[rule_max_risk]:
                    continue
                selected_name = rule["workflow"]
                selected_reason = f"matched rule {rule['id']}"
                effective_risk = max_risk(effective_risk, rule.get("min_risk", "low"))
                break

        if not selected_name:
            selected_name = "feature"
            selected_reason = "fallback to feature workflow"

        # Critical risk must NEVER run on fast-track
        if effective_risk == "critical" and selected_name != "incident":
            selected_name = "critical"
            selected_reason += " (elevated to critical workflow due to critical risk)"

        if selected_name not in project.enabled_workflows:
            # Escalate to critical or feature if available, otherwise fail loudly
            if "critical" in project.enabled_workflows and effective_risk in ("high", "critical"):
                selected_name = "critical"
            elif "feature" in project.enabled_workflows:
                selected_name = "feature"
            else:
                raise WorkflowError(
                    f"Selected workflow {selected_name!r} is not enabled for project {project.id!r}"
                )

        wf = self.get_workflow(selected_name)
        effective_risk = max_risk(effective_risk, wf.get("default_risk", "low"))
        stages = self.get_stages(selected_name)
        return WorkflowSelection(
            workflow=selected_name,
            risk_level=effective_risk,
            reason=selected_reason,
            initial_stage=stages[0].id,
            stages=stages,
        )

    def transition(
        self,
        *,
        workflow_name: str,
        current_stage: str,
        outcome: str,
        loop_count: int = 0,
    ) -> tuple[str, bool]:
        """Compute next stage and whether human escalation is triggered.

        Returns `(next_stage_id, escalate_to_human)`.
        """
        stage = self.get_stage(workflow_name, current_stage)
        if outcome == "success":
            return stage.next_stage, False
        if outcome == "reject":
            if stage.on_reject:
                if loop_count >= stage.max_loops:
                    return "blocked", True
                return stage.on_reject, False
            return stage.on_failure, True
        if outcome == "failure":
            return stage.on_failure, stage.on_failure in ("blocked", "failed")
        raise WorkflowError(f"Unknown stage outcome: {outcome!r}")

    def is_mitigation_authorized(self, operation: str) -> bool:
        """For Incident workflows, restrict automated mitigation to explicitly authorized operations."""
        incident_wf = self._workflows.get("incident") or {}
        allowed = set(incident_wf.get("authorized_mitigations") or [])
        return operation in allowed
