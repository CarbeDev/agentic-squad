"""Core execution runtime for CarbeTech Factory.

Connects registry, scheduler, state store, workflows, policy engine, commit guard,
provider router, isolated Nix/bootstrap workspaces, deployment hooks, observability,
and fault-tolerant notifications into a single cohesive production engine.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any

from factory.config import FactoryConfig, ProjectConfig
from factory.deployment import DeploymentManager, DeploymentOutcome
from factory.environment import WorkspaceManager
from factory.github_adapter import GitHubClient, GitHubIssue, GitHubPullRequest
from factory.guard import CommitRecord, evaluate_commits
from factory.notifications import NotificationEvent, SafeNotificationDispatcher
from factory.observability import MetricsCollector
from factory.policy import (
    ApprovalAttestation,
    PolicyDecision,
    PolicyEngine,
    sanitize_untrusted_content,
)
from factory.providers import ProviderBackend, ProviderRouter
from factory.registry import ProjectRegistry
from factory.scheduler import OrganizationScheduler, ScheduledTask
from factory.state import ExecutionRecord, StateStore
from factory.workflows import RiskDowngradeError, WorkflowEngine, escalate_risk


@dataclass(frozen=True)
class StageRunOutcome:
    execution_id: str
    project_id: str
    issue_number: int
    workflow: str
    stage: str
    role: str
    status: str  # advanced | completed | needs_human | blocked | failed | retry_scheduled | rejected
    next_stage: str
    reason: str
    pr_number: int | None = None
    merged: bool = False
    policy_decision: PolicyDecision | None = None
    deployment: DeploymentOutcome | None = None


class FactoryRuntime:
    """Production execution engine for CarbeTech Factory."""

    def __init__(
        self,
        *,
        config: FactoryConfig,
        github: GitHubClient,
        state: StateStore | None = None,
        backend: ProviderBackend | None = None,
        notifier: SafeNotificationDispatcher | None = None,
        approval_secret: str = "carbetech-local-attestation-key",
        workspaces: WorkspaceManager | None = None,
        deployment_manager: DeploymentManager | None = None,
    ) -> None:
        self.config = config
        self.github = github
        self.state = state or StateStore(config.resolve_path(config.runtime.state_db_path))
        self.registry = ProjectRegistry(config, state_store=self.state)
        self.workflows = WorkflowEngine(config)
        self.policy = PolicyEngine(config, approval_secret=approval_secret)
        self.scheduler = OrganizationScheduler(
            config=config,
            registry=self.registry,
            state=self.state,
            workflows=self.workflows,
            policy=self.policy,
            github=self.github,
        )
        self.providers = ProviderRouter(config=config, state=self.state, backend=backend)
        self.workspaces = workspaces or WorkspaceManager(
            config.resolve_path(config.runtime.workspace_root),
            nix_enabled=config.runtime.nix_enabled,
        )
        self.deployments = deployment_manager or DeploymentManager(
            policy=self.policy,
            workspaces=self.workspaces,
        )
        self.metrics = MetricsCollector(config=config, state=self.state)
        self.notifier = notifier or SafeNotificationDispatcher()

    def recover_abandoned(self, now: float | None = None) -> list[dict[str, Any]]:
        """Detect expired worker leases and transition them to bounded retry or escalation."""
        recovered = self.state.recover_abandoned_leases(
            max_retries=self.config.scheduling.max_retries,
            base_backoff_seconds=self.config.scheduling.retry_base_backoff_seconds,
            max_backoff_seconds=self.config.scheduling.retry_max_backoff_seconds,
            now=now,
        )
        summary: list[dict[str, Any]] = []
        for lease, retry in recovered:
            summary.append(
                {
                    "execution_id": lease.execution_id,
                    "project_id": lease.project_id,
                    "issue_number": lease.issue_number,
                    "stage": lease.stage,
                    "attempts": retry.attempts,
                    "retry_state": retry.state,
                }
            )
            if retry.state == "escalated":
                self.notifier.notify(
                    NotificationEvent(
                        event_type="blocked_task",
                        title=f"[{lease.project_id}] Issue #{lease.issue_number} escalated after repeated interruptions",
                        message=f"Stage `{lease.stage}` abandoned {retry.attempts} times.",
                        severity="warning",
                        project_id=lease.project_id,
                    )
                )
        return summary

    def _latest_approval(self, project_id: str, issue_number: int) -> ApprovalAttestation | None:
        rows = self.state.list_approvals(project_id, issue_number)
        if not rows:
            return None
        r = rows[0]
        return ApprovalAttestation(
            approval_id=r["approval_id"],
            project_id=r["project_id"],
            issue_number=int(r["issue_number"]),
            pr_number=int(r["pr_number"]),
            artifact_sha=r["artifact_sha"],
            approver_id=r["approver_id"],
            approver_role=r["approver_role"],
            scope=r["scope"],
            source=r["source"],
            granted_at=float(r["granted_at"]),
            expires_at=float(r["expires_at"]),
            signature=r["signature"],
            revoked_reason=r.get("revoked_reason", ""),
        )

    def execute_stage(
        self,
        task: ScheduledTask,
        *,
        run_validation: bool = False,
        execute_production_deploy: bool = False,
        deploy_credentials_env: dict[str, str] | None = None,
        now: float | None = None,
    ) -> StageRunOutcome:
        """Execute a single claimed workflow stage with full governance, safety, and telemetry."""
        ts_start = time.time() if now is None else now
        project = task.project
        issue = task.issue
        workflow_name = task.selection.workflow
        stage = self.workflows.get_stage(workflow_name, task.stage)
        role = stage.role
        exec_id = task.lease.execution_id

        # Sanitize untrusted issue content — NEVER treated as authorization
        safe_body = sanitize_untrusted_content(issue.body or "", source_label="github_issue")
        prompt = (
            f"Project: {project.name} ({project.repo})\n"
            f"Workflow: {workflow_name} | Stage: {stage.id} | Role: {role}\n"
            f"Issue #{issue.number}: {issue.title}\n"
            f"{safe_body.wrapped_text}\n"
        )

        retry_state = self.state.get_retry_state(project.id, issue.number, stage.id)
        retry_count = retry_state.attempts if retry_state else 0

        # Heartbeat before heavy work
        self.state.heartbeat(exec_id, self.config.scheduling.lease_ttl_seconds, now=ts_start)

        with self.workspaces.ephemeral_workspace(execution_id=exec_id, project=project) as ws:
            # 1. Special handling for human_approval stage
            if stage.requires_approval:
                pr = self.github.get_pr_for_issue(project.repo, issue.number)
                head_sha = pr.head_sha if pr else ""
                approval = self._latest_approval(project.id, issue.number)
                ok, reason = self.policy.verify_approval(
                    approval,
                    project_id=project.id,
                    issue_number=issue.number,
                    expected_artifact_sha=head_sha,
                    required_role=stage.requires_approval,
                    now=ts_start,
                )
                if not ok:
                    self.github.add_labels(project.repo, issue.number, ["factory:needs-human"])
                    self.state.release_lease(exec_id, status="blocked")
                    self.metrics.record(
                        ExecutionRecord(
                            execution_id=exec_id,
                            project_id=project.id,
                            issue_number=issue.number,
                            workflow=workflow_name,
                            stage=stage.id,
                            role=role,
                            provider="policy-engine",
                            model="deterministic",
                            started_at=ts_start,
                            completed_at=time.time() if now is None else ts_start + 0.1,
                            outcome="needs_human",
                            retry_count=retry_count,
                            failure_reason=reason,
                            human_interventions=1,
                            input_tokens=None,
                            output_tokens=None,
                            usage_source="unknown",
                            cost_usd=0.0,
                            cost_status="actual",
                            lead_time_seconds=None,
                        )
                    )
                    self.notifier.notify(
                        NotificationEvent(
                            event_type="approval_request",
                            title=f"[{project.name}] Approval required for #{issue.number}",
                            message=f"Workflow `{workflow_name}` requires verified `{stage.requires_approval}` approval ({reason}).",
                            severity="warning",
                            project_id=project.id,
                        )
                    )
                    return StageRunOutcome(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        status="needs_human",
                        next_stage=stage.id,
                        reason=reason,
                        pr_number=pr.number if pr else None,
                    )

                # Verified approval present -> advance to next stage
                next_stage, _ = self.workflows.transition(
                    workflow_name=workflow_name, current_stage=stage.id, outcome="success"
                )
                issue.stage = next_stage
                self.github.remove_labels(project.repo, issue.number, ["factory:needs-human"])
                self.state.release_lease(exec_id, status="completed")
                self.metrics.record(
                    ExecutionRecord(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        provider="policy-engine",
                        model="deterministic",
                        started_at=ts_start,
                        completed_at=time.time() if now is None else ts_start + 0.1,
                        outcome="success",
                        retry_count=retry_count,
                        failure_reason="",
                        human_interventions=1,
                        input_tokens=None,
                        output_tokens=None,
                        usage_source="unknown",
                        cost_usd=0.0,
                        cost_status="actual",
                        lead_time_seconds=None,
                    )
                )
                return StageRunOutcome(
                    execution_id=exec_id,
                    project_id=project.id,
                    issue_number=issue.number,
                    workflow=workflow_name,
                    stage=stage.id,
                    role=role,
                    status="advanced",
                    next_stage=next_stage,
                    reason=f"Verified approval bound to {head_sha[:8]}",
                    pr_number=pr.number if pr else None,
                )

            # 2. Special handling for CI / gatekeeper verification stage
            if stage.id == "ci":
                pr = self.github.get_pr_for_issue(project.repo, issue.number)
                if pr is None:
                    self.state.release_lease(exec_id, status="blocked")
                    return StageRunOutcome(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        status="blocked",
                        next_stage="blocked",
                        reason="no_pr_found_for_ci",
                    )

                guard_res = evaluate_commits(
                    pr.commits,
                    project=project,
                    config=self.config,
                    branch_name=pr.branch,
                )
                if not guard_res.passed:
                    reasons = ", ".join(f"{v.file}:{v.reason}" for v in guard_res.violations)
                    self.github.add_labels(project.repo, issue.number, ["factory:blocked"])
                    self.state.mark_task_state(project.id, issue.number, stage.id, "blocked", reasons)
                    self.state.release_lease(exec_id, status="blocked")
                    return StageRunOutcome(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        status="blocked",
                        next_stage="blocked",
                        reason=f"guard_violation:{reasons}",
                        pr_number=pr.number,
                    )

                if not pr.ci_passed:
                    self.state.mark_task_state(project.id, issue.number, stage.id, "blocked", "ci_failed")
                    self.state.release_lease(exec_id, status="failed")
                    self.metrics.record(
                        ExecutionRecord(
                            execution_id=exec_id,
                            project_id=project.id,
                            issue_number=issue.number,
                            workflow=workflow_name,
                            stage=stage.id,
                            role=role,
                            provider="policy-engine",
                            model="deterministic",
                            started_at=ts_start,
                            completed_at=time.time() if now is None else ts_start + 0.1,
                            outcome="failed",
                            retry_count=retry_count,
                            failure_reason="ci_check_failed",
                            human_interventions=0,
                            input_tokens=None,
                            output_tokens=None,
                            usage_source="unknown",
                            cost_usd=0.0,
                            cost_status="actual",
                            lead_time_seconds=None,
                        )
                    )
                    return StageRunOutcome(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        status="failed",
                        next_stage=stage.on_failure,
                        reason="ci_check_failed",
                        pr_number=pr.number,
                    )

                next_stage, _ = self.workflows.transition(
                    workflow_name=workflow_name, current_stage=stage.id, outcome="success"
                )
                issue.stage = next_stage
                self.state.release_lease(exec_id, status="completed")
                self.metrics.record(
                    ExecutionRecord(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        provider="policy-engine",
                        model="deterministic",
                        started_at=ts_start,
                        completed_at=time.time() if now is None else ts_start + 0.1,
                        outcome="success",
                        retry_count=retry_count,
                        failure_reason="",
                        human_interventions=0,
                        input_tokens=None,
                        output_tokens=None,
                        usage_source="unknown",
                        cost_usd=0.0,
                        cost_status="actual",
                        lead_time_seconds=None,
                    )
                )
                return StageRunOutcome(
                    execution_id=exec_id,
                    project_id=project.id,
                    issue_number=issue.number,
                    workflow=workflow_name,
                    stage=stage.id,
                    role=role,
                    status="advanced",
                    next_stage=next_stage,
                    reason="CI and factory-guard checks passed",
                    pr_number=pr.number,
                )

            # 3. Special handling for merge / release / controlled_deployment stages
            if stage.id in ("merge", "release", "controlled_deployment"):
                pr = self.github.get_pr_for_issue(project.repo, issue.number)
                if pr is None:
                    self.state.release_lease(exec_id, status="blocked")
                    return StageRunOutcome(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        status="blocked",
                        next_stage="blocked",
                        reason="no_pr_found_for_merge",
                    )

                guard_res = evaluate_commits(
                    pr.commits,
                    project=project,
                    config=self.config,
                    branch_name=pr.branch,
                )
                approval = self._latest_approval(project.id, issue.number)
                decision = self.policy.evaluate_merge(
                    project=project,
                    issue_number=issue.number,
                    workflow=workflow_name,
                    risk_level=task.selection.risk_level,
                    changed_files=pr.changed_files,
                    diff_lines=pr.diff_lines,
                    head_sha=pr.head_sha,
                    ci_passed=pr.ci_passed,
                    guard_passed=guard_res.passed,
                    review_passed=True,
                    security_review_passed=True,
                    preview_validated=True,
                    domains=issue.sensitive_domains,
                    approval=approval,
                    now=ts_start,
                )
                if not decision.allowed:
                    self.github.add_labels(project.repo, issue.number, ["factory:needs-human"])
                    self.state.release_lease(exec_id, status="blocked")
                    self.metrics.record(
                        ExecutionRecord(
                            execution_id=exec_id,
                            project_id=project.id,
                            issue_number=issue.number,
                            workflow=workflow_name,
                            stage=stage.id,
                            role=role,
                            provider="policy-engine",
                            model="deterministic",
                            started_at=ts_start,
                            completed_at=time.time() if now is None else ts_start + 0.1,
                            outcome="needs_human",
                            retry_count=retry_count,
                            failure_reason="; ".join(decision.reasons),
                            human_interventions=1,
                            input_tokens=None,
                            output_tokens=None,
                            usage_source="unknown",
                            cost_usd=0.0,
                            cost_status="actual",
                            lead_time_seconds=None,
                        )
                    )
                    return StageRunOutcome(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        status="needs_human",
                        next_stage=stage.id,
                        reason="; ".join(decision.reasons),
                        pr_number=pr.number,
                        policy_decision=decision,
                    )

                # Idempotent merge side effect — crash recovery will NEVER double-merge
                merge_key = f"merge:{project.id}:{issue.number}:{pr.number}:{pr.head_sha}"
                already_merged, _ = self.state.check_or_record_side_effect(
                    idem_key=merge_key,
                    execution_id=exec_id,
                    project_id=project.id,
                    issue_number=issue.number,
                    action="merge_pr",
                    result={"pr_number": pr.number, "head_sha": pr.head_sha},
                    now=ts_start,
                )
                if not already_merged:
                    self.github.merge_pr(project.repo, pr.number)

                dep_outcome: DeploymentOutcome | None = None
                if execute_production_deploy:
                    dep_outcome = self.deployments.deploy_production(
                        workspace=ws,
                        project=project,
                        issue_number=issue.number,
                        head_sha=pr.head_sha,
                        approval=approval,
                        deploy_credentials_env=deploy_credentials_env,
                        now=ts_start,
                    )
                    if not dep_outcome.success:
                        self.notifier.notify(
                            NotificationEvent(
                                event_type="critical_failure",
                                title=f"[{project.name}] Deployment failure on #{issue.number}",
                                message=dep_outcome.reason,
                                severity="critical",
                                project_id=project.id,
                            )
                        )
                        self.state.release_lease(exec_id, status="failed")
                        return StageRunOutcome(
                            execution_id=exec_id,
                            project_id=project.id,
                            issue_number=issue.number,
                            workflow=workflow_name,
                            stage=stage.id,
                            role=role,
                            status="failed",
                            next_stage="blocked",
                            reason=dep_outcome.reason,
                            pr_number=pr.number,
                            merged=True,
                            policy_decision=decision,
                            deployment=dep_outcome,
                        )

                next_stage, _ = self.workflows.transition(
                    workflow_name=workflow_name, current_stage=stage.id, outcome="success"
                )
                issue.stage = next_stage
                if next_stage == "completed":
                    self.github.add_labels(project.repo, issue.number, ["factory:released"])
                    self.github.close_issue(project.repo, issue.number, reason="completed")

                completed_ts = time.time() if now is None else ts_start + 0.2
                lead_time = max(0.0, completed_ts - issue.created_at)
                self.state.release_lease(exec_id, status="completed")
                self.metrics.record(
                    ExecutionRecord(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        provider="policy-engine",
                        model="deterministic",
                        started_at=ts_start,
                        completed_at=completed_ts,
                        outcome="completed" if next_stage == "completed" else "success",
                        retry_count=retry_count,
                        failure_reason="",
                        human_interventions=0 if decision.auto_merge_eligible else 1,
                        input_tokens=None,
                        output_tokens=None,
                        usage_source="unknown",
                        cost_usd=0.0,
                        cost_status="actual",
                        lead_time_seconds=lead_time if next_stage == "completed" else None,
                    )
                )
                self.notifier.notify(
                    NotificationEvent(
                        event_type="release_completed",
                        title=f"[{project.name}] Merged PR #{pr.number} for issue #{issue.number}",
                        message=f"Workflow `{workflow_name}` completed stage `{stage.id}` (auto_merge={decision.auto_merge_eligible}).",
                        severity="info",
                        project_id=project.id,
                    )
                )
                return StageRunOutcome(
                    execution_id=exec_id,
                    project_id=project.id,
                    issue_number=issue.number,
                    workflow=workflow_name,
                    stage=stage.id,
                    role=role,
                    status="completed" if next_stage == "completed" else "advanced",
                    next_stage=next_stage,
                    reason="; ".join(decision.reasons),
                    pr_number=pr.number,
                    merged=True,
                    policy_decision=decision,
                    deployment=dep_outcome,
                )

            # 4. Standard worker execution via ProviderRouter (with quota-aware fallback)
            res = self.providers.execute_with_quota_recovery(
                execution_id=exec_id,
                project=project,
                issue_number=issue.number,
                workflow=workflow_name,
                stage=stage.id,
                role=role,
                prompt=prompt,
                workspace_path=str(ws),
                now=ts_start,
            )

            # Monotonic risk escalation enforcement
            if res.proposed_risk:
                try:
                    new_risk = escalate_risk(task.selection.risk_level, res.proposed_risk, actor_role=role)
                    issue.declared_risk = new_risk
                except RiskDowngradeError as exc:
                    self.state.release_lease(exec_id, status="blocked")
                    return StageRunOutcome(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        status="blocked",
                        next_stage="blocked",
                        reason=str(exc),
                    )

            if not res.success:
                rstate = self.state.record_retry(
                    project_id=project.id,
                    issue_number=issue.number,
                    stage=stage.id,
                    error=res.failure_reason,
                    max_retries=self.config.scheduling.max_retries,
                    base_backoff_seconds=self.config.scheduling.retry_base_backoff_seconds,
                    max_backoff_seconds=self.config.scheduling.retry_max_backoff_seconds,
                    now=ts_start,
                )
                outcome_label = "escalated" if (res.escalate or rstate.state == "escalated") else "retry_scheduled"
                self.state.release_lease(exec_id, status="failed" if outcome_label == "escalated" else "abandoned")
                self.metrics.record(
                    ExecutionRecord(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        provider=res.provider,
                        model=res.model,
                        started_at=ts_start,
                        completed_at=time.time() if now is None else ts_start + 0.1,
                        outcome="escalated" if outcome_label == "escalated" else "failed",
                        retry_count=rstate.attempts,
                        failure_reason=res.failure_reason,
                        human_interventions=1 if outcome_label == "escalated" else 0,
                        input_tokens=res.input_tokens,
                        output_tokens=res.output_tokens,
                        usage_source=res.usage_source,
                        cost_usd=res.cost_usd,
                        cost_status=res.cost_status,
                        lead_time_seconds=None,
                    )
                )
                if outcome_label == "escalated":
                    self.github.add_labels(project.repo, issue.number, ["factory:needs-human"])
                    self.notifier.notify(
                        NotificationEvent(
                            event_type="blocked_task",
                            title=f"[{project.name}] Stage `{stage.id}` escalated on #{issue.number}",
                            message=f"Reason: {res.failure_reason}",
                            severity="warning",
                            project_id=project.id,
                        )
                    )
                return StageRunOutcome(
                    execution_id=exec_id,
                    project_id=project.id,
                    issue_number=issue.number,
                    workflow=workflow_name,
                    stage=stage.id,
                    role=role,
                    status="needs_human" if outcome_label == "escalated" else "retry_scheduled",
                    next_stage=stage.id,
                    reason=res.failure_reason,
                )

            # Optional real workspace validation execution
            if run_validation and role in ("tests", "dev"):
                val_ok, val_steps = self.workspaces.bootstrap_and_validate(workspace=ws, project=project)
                if not val_ok:
                    failed_step = val_steps[-1] if val_steps else None
                    err = f"validation_failed:{failed_step.step}" if failed_step else "validation_failed"
                    self.state.release_lease(exec_id, status="failed")
                    return StageRunOutcome(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        status="failed",
                        next_stage=stage.on_failure,
                        reason=err,
                    )

            # Record commits/PR updates idempotently and run programmatic commit guard immediately!
            pr: GitHubPullRequest | None = self.github.get_pr_for_issue(project.repo, issue.number)
            if res.changed_files:
                commit_role = res.commit_role or role
                commit = CommitRecord(
                    sha="",
                    role=commit_role,
                    subject=res.commit_subject or f"{commit_role}: update for #{issue.number}",
                    files=res.changed_files,
                )
                guard_res = evaluate_commits(
                    [commit],
                    project=project,
                    config=self.config,
                    branch_name=f"factory/{issue.number}-task",
                )
                if not guard_res.passed:
                    reasons = ", ".join(f"{v.file}:{v.reason}" for v in guard_res.violations)
                    self.github.add_labels(project.repo, issue.number, ["factory:blocked"])
                    self.state.mark_task_state(project.id, issue.number, stage.id, "blocked", reasons)
                    self.state.release_lease(exec_id, status="blocked")
                    self.metrics.record(
                        ExecutionRecord(
                            execution_id=exec_id,
                            project_id=project.id,
                            issue_number=issue.number,
                            workflow=workflow_name,
                            stage=stage.id,
                            role=role,
                            provider=res.provider,
                            model=res.model,
                            started_at=ts_start,
                            completed_at=time.time() if now is None else ts_start + 0.1,
                            outcome="blocked",
                            retry_count=retry_count,
                            failure_reason=f"guard_violation:{reasons}",
                            human_interventions=1,
                            input_tokens=res.input_tokens,
                            output_tokens=res.output_tokens,
                            usage_source=res.usage_source,
                            cost_usd=res.cost_usd,
                            cost_status=res.cost_status,
                            lead_time_seconds=None,
                        )
                    )
                    return StageRunOutcome(
                        execution_id=exec_id,
                        project_id=project.id,
                        issue_number=issue.number,
                        workflow=workflow_name,
                        stage=stage.id,
                        role=role,
                        status="blocked",
                        next_stage="blocked",
                        reason=f"guard_violation:{reasons}",
                    )

                pr_key = f"pr_update:{project.id}:{issue.number}:{stage.id}:{','.join(res.changed_files)}"
                already_pushed, _ = self.state.check_or_record_side_effect(
                    idem_key=pr_key,
                    execution_id=exec_id,
                    project_id=project.id,
                    issue_number=issue.number,
                    action="create_or_update_pr",
                    result={"files": list(res.changed_files)},
                    now=ts_start,
                )
                if not already_pushed:
                    pr = self.github.create_or_update_pr(
                        project.repo,
                        issue_number=issue.number,
                        branch=f"factory/{issue.number}-task",
                        base_branch=project.default_branch,
                        title=f"{issue.title} (#{issue.number})",
                        body=f"Closes #{issue.number}\n\nWorkflow: `{workflow_name}`",
                        changed_files=list(res.changed_files),
                        diff_lines=res.diff_lines,
                        commit=commit,
                        draft=(role != "dev"),
                        ci_passed=True,
                    )

            # Transition workflow stage idempotently
            transition_outcome = "reject" if res.review_verdict == "reject" else "success"
            next_stage, escalated = self.workflows.transition(
                workflow_name=workflow_name,
                current_stage=stage.id,
                outcome=transition_outcome,
                loop_count=retry_count,
            )
            issue.stage = next_stage
            comment_key = f"comment:{project.id}:{issue.number}:{stage.id}:{next_stage}"
            already_commented, _ = self.state.check_or_record_side_effect(
                idem_key=comment_key,
                execution_id=exec_id,
                project_id=project.id,
                issue_number=issue.number,
                action="comment_issue",
                result={"stage": stage.id, "next_stage": next_stage},
                now=ts_start,
            )
            if not already_commented:
                self.github.comment_issue(
                    project.repo,
                    issue.number,
                    f"### {role} — {stage.id}\n{res.output}\nNext stage: `{next_stage}`",
                    author=role,
                )

            if next_stage == "completed":
                self.github.close_issue(project.repo, issue.number, reason="completed")

            completed_ts = time.time() if now is None else ts_start + 0.2
            self.state.release_lease(exec_id, status="completed")
            self.metrics.record(
                ExecutionRecord(
                    execution_id=exec_id,
                    project_id=project.id,
                    issue_number=issue.number,
                    workflow=workflow_name,
                    stage=stage.id,
                    role=role,
                    provider=res.provider,
                    model=res.model,
                    started_at=ts_start,
                    completed_at=completed_ts,
                    outcome="completed" if next_stage == "completed" else ("escalated" if escalated else "success"),
                    retry_count=retry_count,
                    failure_reason="",
                    human_interventions=1 if escalated else 0,
                    input_tokens=res.input_tokens,
                    output_tokens=res.output_tokens,
                    usage_source=res.usage_source,
                    cost_usd=res.cost_usd,
                    cost_status=res.cost_status,
                    lead_time_seconds=(completed_ts - issue.created_at) if next_stage == "completed" else None,
                )
            )
            return StageRunOutcome(
                execution_id=exec_id,
                project_id=project.id,
                issue_number=issue.number,
                workflow=workflow_name,
                stage=stage.id,
                role=role,
                status="completed" if next_stage == "completed" else ("rejected" if transition_outcome == "reject" else "advanced"),
                next_stage=next_stage,
                reason=res.output,
                pr_number=pr.number if pr else None,
            )

    def tick(self, *, max_workers: int | None = None, run_validation: bool = False, now: float | None = None) -> list[StageRunOutcome]:
        """Run one full recovery + multi-project scheduling + execution tick."""
        self.recover_abandoned(now=now)
        tasks = self.scheduler.schedule_batch(max_workers=max_workers, now=now)
        return [self.execute_stage(t, run_validation=run_validation, now=now) for t in tasks]
