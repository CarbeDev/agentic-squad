"""Core execution runtime for CarbeTech Factory.

Single authoritative finalization pipeline (`finalize_stage`) shared identically by:
  - Native Orca automations (`precheck` -> `claim` -> Orca bot -> `finalize`)
  - Batch Python runtime (`tick` -> `claim` -> `execute_stage` -> `finalize_stage`)

Guarantees:
  - Persistent workflow stage transitions on GitHub labels (`factory:stage:*`).
  - Strict 3-state review verdicts (`approved`, `changes_requested`, `inconclusive`);
    only `approved` advances and records a SHA-bound stage attestation.
  - Atomic SHA-bound merges (`--match-head-commit <pr.head_sha>`).
  - Two-phase idempotency reconciled against real GitHub state for merges,
    PR creation/updates, and GitHub comments.
  - Real parallel execution in `tick()` via `ThreadPoolExecutor`.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any

from factory.config import FactoryConfig, ProjectConfig
from factory.deployment import DeploymentManager, DeploymentOutcome
from factory.environment import (
    WorkspaceManager,
    inspect_workspace_git_changes,
    push_workspace_branch,
)
from factory.github_adapter import GitHubClient, GitHubIssue, GitHubPullRequest
from factory.guard import CommitRecord, evaluate_commits
from factory.notifications import NotificationEvent, SafeNotificationDispatcher
from factory.observability import MetricsCollector
from factory.policy import (
    ApprovalAttestation,
    PolicyDecision,
    PolicyEngine,
    resolve_approval_secret,
    sanitize_untrusted_content,
)
from factory.providers import (
    ExecutionResult,
    ProviderBackend,
    ProviderRouter,
    REVIEW_ROLES,
    VALID_REVIEW_VERDICTS,
    parse_structured_review_verdict,
)
from factory.registry import ProjectRegistry
from factory.scheduler import OrganizationScheduler, ScheduledTask
from factory.state import ExecutionRecord, Lease, StateStore
from factory.workflows import RiskDowngradeError, WorkflowEngine, escalate_risk


STAGE_TO_ATTESTATION_TYPE = {
    "review": "code_review",
    "code_review": "code_review",
    "security_review": "security_review",
    "preview_validation": "preview_validation",
}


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
        approval_secret: str | None = None,
        workspaces: WorkspaceManager | None = None,
        deployment_manager: DeploymentManager | None = None,
    ) -> None:
        self.config = config
        self.github = github
        self._approval_secret = resolve_approval_secret(approval_secret)
        self.state = state or StateStore(config.resolve_path(config.runtime.state_db_path))
        self.registry = ProjectRegistry(config, state_store=self.state)
        self.workflows = WorkflowEngine(config)
        self.policy = PolicyEngine(config, approval_secret=self._approval_secret)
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

    def _transition_issue_stage(
        self,
        *,
        project: ProjectConfig,
        issue: GitHubIssue,
        workflow_name: str,
        current_stage_id: str,
        next_stage_id: str,
    ) -> None:
        """Persist workflow stage transitions durably onto GitHub issue labels."""
        to_remove = [
            lbl for lbl in self.workflows.all_stage_labels(workflow_name) if lbl in issue.labels
        ]
        if to_remove:
            self.github.remove_labels(project.repo, issue.number, to_remove)

        if next_stage_id == "completed":
            self.github.add_labels(project.repo, issue.number, ["factory:released"])
        elif next_stage_id == "blocked":
            self.github.add_labels(project.repo, issue.number, ["factory:blocked"])
        elif next_stage_id == "failed":
            self.github.add_labels(project.repo, issue.number, ["factory:failed"])
        else:
            next_labels = self.workflows.stage_labels_for(workflow_name, next_stage_id)
            self.github.add_labels(project.repo, issue.number, next_labels)

        issue.stage = next_stage_id

    def _post_comment_reconciled(
        self,
        *,
        project: ProjectConfig,
        issue: GitHubIssue,
        comment_key: str,
        execution_id: str,
        body: str,
        author: str,
        now: float,
    ) -> None:
        """Two-phase idempotent GitHub comment reconciled against existing issue comments."""
        marker = f"<!-- factory:idem={comment_key} -->"
        full_body = f"{body}\n\n{marker}"

        # Reconcile against real GitHub comments first!
        fresh_issue = self.github.get_issue(project.repo, issue.number) or issue
        if any(marker in (c.get("body") or "") for c in fresh_issue.comments):
            self.state.begin_side_effect(
                idem_key=comment_key,
                execution_id=execution_id,
                project_id=project.id,
                issue_number=issue.number,
                action="comment_issue",
                now=now,
            )
            self.state.commit_side_effect(idem_key=comment_key, result={"reconciled": True})
            return

        if self.state.get_side_effect_status(comment_key) == "committed":
            return

        self.state.begin_side_effect(
            idem_key=comment_key,
            execution_id=execution_id,
            project_id=project.id,
            issue_number=issue.number,
            action="comment_issue",
            now=now,
        )
        self.github.comment_issue(project.repo, issue.number, full_body, author=author)
        self.state.commit_side_effect(idem_key=comment_key, result={"reconciled": False})

    def _upsert_pr_reconciled(
        self,
        *,
        project: ProjectConfig,
        issue: GitHubIssue,
        pr_key: str,
        execution_id: str,
        branch_name: str,
        workflow_name: str,
        changed_files: list[str],
        diff_lines: int,
        commit: CommitRecord,
        draft: bool,
        now: float,
    ) -> GitHubPullRequest:
        """Two-phase idempotent PR creation/update reconciled against real GitHub PR state."""
        existing_pr = self.github.get_pr_for_issue(project.repo, issue.number)

        # Reconcile: if PR already exists with this exact commit SHA or already committed, skip duplicate mutation
        if existing_pr is not None and (
            (commit.sha and existing_pr.head_sha == commit.sha)
            or self.state.get_side_effect_status(pr_key) == "committed"
        ):
            self.state.begin_side_effect(
                idem_key=pr_key,
                execution_id=execution_id,
                project_id=project.id,
                issue_number=issue.number,
                action="create_or_update_pr",
                now=now,
            )
            self.state.commit_side_effect(
                idem_key=pr_key,
                result={"pr_number": existing_pr.number, "head_sha": existing_pr.head_sha, "reconciled": True},
            )
            return existing_pr

        self.state.begin_side_effect(
            idem_key=pr_key,
            execution_id=execution_id,
            project_id=project.id,
            issue_number=issue.number,
            action="create_or_update_pr",
            now=now,
        )
        pr = self.github.create_or_update_pr(
            project.repo,
            issue_number=issue.number,
            branch=branch_name,
            base_branch=project.default_branch,
            title=f"{issue.title} (#{issue.number})",
            body=f"Closes #{issue.number}\n\nWorkflow: `{workflow_name}`",
            changed_files=changed_files,
            diff_lines=diff_lines,
            commit=commit,
            draft=draft,
            ci_passed=True,
        )
        self.state.commit_side_effect(
            idem_key=pr_key,
            result={"pr_number": pr.number, "head_sha": pr.head_sha, "reconciled": False},
        )
        return pr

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

    # --- Single unified finalization pipeline (shared by Orca & Python tick) -

    def finalize_execution(
        self,
        *,
        execution_id: str,
        workspace: Path | None = None,
        result: ExecutionResult | None = None,
        output_text: str = "",
        verdict: str | None = None,
        failed: bool = False,
        failure_reason: str = "",
        base_sha: str = "",
        run_validation: bool = False,
        execute_production_deploy: bool = False,
        deploy_credentials_env: dict[str, str] | None = None,
        now: float | None = None,
    ) -> StageRunOutcome:
        """Finalize an active lease started externally (e.g. by an Orca automation)."""
        lease = self.state.get_lease(execution_id)
        if lease is None:
            raise ValueError(f"Unknown execution_id: {execution_id!r}")

        project = self.registry.get(lease.project_id)
        issue = self.github.get_issue(project.repo, lease.issue_number)
        if issue is None:
            self.state.release_lease(execution_id, status="failed")
            raise ValueError(f"Issue {project.repo}#{lease.issue_number} not found on GitHub")

        stage = self.workflows.get_stage(lease.workflow, lease.stage)
        rcfg = self.providers.resolve_role_config(lease.role, project)

        if result is None and not stage.requires_approval and stage.id not in ("ci", "merge", "release", "controlled_deployment"):
            changed_files: tuple[str, ...] = ()
            diff_lines = 0
            commits: tuple[CommitRecord, ...] = ()
            head_sha = ""
            commit_subject = ""
            commit_role = lease.role

            if workspace is not None and (workspace / ".git").exists():
                git_changes = inspect_workspace_git_changes(
                    workspace, base_sha=base_sha, default_role=lease.role
                )
                changed_files = git_changes.changed_files
                diff_lines = git_changes.diff_lines
                commits = git_changes.commits
                head_sha = git_changes.head_sha
                if commits:
                    commit_subject = commits[-1].subject
                    commit_role = commits[-1].role or lease.role

            if verdict is not None:
                norm_v = verdict.strip().lower()
                resolved_verdict = norm_v if norm_v in VALID_REVIEW_VERDICTS else "inconclusive"
            elif lease.role in REVIEW_ROLES:
                resolved_verdict = parse_structured_review_verdict(output_text)
            else:
                resolved_verdict = "approved"

            result = ExecutionResult(
                success=not failed,
                provider=rcfg.primary.provider,
                model=rcfg.primary.model,
                output=output_text,
                changed_files=changed_files,
                diff_lines=diff_lines,
                commit_subject=commit_subject,
                commit_role=commit_role,
                commits=commits,
                head_sha=head_sha,
                review_verdict=resolved_verdict,
                failure_reason=failure_reason or ("external_worker_failed" if failed else ""),
                usage_source="unknown",
                cost_status="unknown",
            )

        return self.finalize_stage(
            lease=lease,
            project=project,
            issue=issue,
            result=result,
            workspace=workspace,
            run_validation=run_validation,
            execute_production_deploy=execute_production_deploy,
            deploy_credentials_env=deploy_credentials_env,
            now=now,
        )

    def finalize_stage(
        self,
        *,
        lease: Lease,
        project: ProjectConfig,
        issue: GitHubIssue,
        result: ExecutionResult | None = None,
        workspace: Path | None = None,
        run_validation: bool = False,
        execute_production_deploy: bool = False,
        deploy_credentials_env: dict[str, str] | None = None,
        now: float | None = None,
    ) -> StageRunOutcome:
        """Single authoritative finalization pipeline for BOTH Orca automations and `tick()`.

        Enforces policy gates, commit guards, git push, two-phase reconciled GitHub
        updates, strict 3-state review verdicts, SHA-bound attestations, atomic
        `--match-head-commit` merges, stage label transitions, telemetry, and lease release.
        """
        ts_now = time.time() if now is None else now
        ts_start = lease.acquired_at
        workflow_name = lease.workflow
        stage = self.workflows.get_stage(workflow_name, lease.stage)
        role = stage.role
        exec_id = lease.execution_id
        branch_name = f"factory/{issue.number}-task"

        selection = self.workflows.select_workflow(
            project=project,
            issue_type=issue.issue_type,
            labels=issue.labels,
            declared_risk=issue.declared_risk,
            sensitive_domains=issue.sensitive_domains,
            touched_paths=issue.touched_paths,
        )
        retry_state = self.state.get_retry_state(project.id, issue.number, stage.id)
        retry_count = retry_state.attempts if retry_state else 0

        # --- Gate 1: Human approval stage ------------------------------------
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
                now=ts_now,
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
                        completed_at=ts_now,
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

            next_stage, _ = self.workflows.transition(
                workflow_name=workflow_name, current_stage=stage.id, outcome="success"
            )
            self.github.remove_labels(project.repo, issue.number, ["factory:needs-human"])
            self._transition_issue_stage(
                project=project,
                issue=issue,
                workflow_name=workflow_name,
                current_stage_id=stage.id,
                next_stage_id=next_stage,
            )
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
                    completed_at=ts_now,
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

        # --- Gate 2: CI & factory-guard verification stage -------------------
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
                self._transition_issue_stage(
                    project=project,
                    issue=issue,
                    workflow_name=workflow_name,
                    current_stage_id=stage.id,
                    next_stage_id="blocked",
                )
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
                        completed_at=ts_now,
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
            self._transition_issue_stage(
                project=project,
                issue=issue,
                workflow_name=workflow_name,
                current_stage_id=stage.id,
                next_stage_id=next_stage,
            )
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
                    completed_at=ts_now,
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

        # --- Gate 3: Merge / release / controlled_deployment stage -----------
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

            # Verify cryptographic SHA-bound attestations for review / security / preview!
            review_passed = self.state.has_valid_stage_attestation(
                project_id=project.id,
                issue_number=issue.number,
                stage_type="code_review",
                artifact_sha=pr.head_sha,
                secret_key=self._approval_secret,
            )
            security_review_passed = self.state.has_valid_stage_attestation(
                project_id=project.id,
                issue_number=issue.number,
                stage_type="security_review",
                artifact_sha=pr.head_sha,
                secret_key=self._approval_secret,
            )
            preview_validated = self.state.has_valid_stage_attestation(
                project_id=project.id,
                issue_number=issue.number,
                stage_type="preview_validation",
                artifact_sha=pr.head_sha,
                secret_key=self._approval_secret,
            )

            decision = self.policy.evaluate_merge(
                project=project,
                issue_number=issue.number,
                workflow=workflow_name,
                risk_level=selection.risk_level,
                changed_files=pr.changed_files,
                diff_lines=pr.diff_lines,
                head_sha=pr.head_sha,
                ci_passed=pr.ci_passed,
                guard_passed=guard_res.passed,
                review_passed=review_passed,
                security_review_passed=security_review_passed,
                preview_validated=preview_validated,
                domains=issue.sensitive_domains,
                approval=approval,
                now=ts_now,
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
                        completed_at=ts_now,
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

            # Two-phase merge idempotency reconciled against real GitHub PR state,
            # with atomic `--match-head-commit <pr.head_sha>` pinning!
            merge_key = f"merge:{project.id}:{issue.number}:{pr.number}:{pr.head_sha}"
            if pr.state == "merged":
                self.state.begin_side_effect(
                    idem_key=merge_key,
                    execution_id=exec_id,
                    project_id=project.id,
                    issue_number=issue.number,
                    action="merge_pr",
                    now=ts_now,
                )
                self.state.commit_side_effect(
                    idem_key=merge_key,
                    result={"pr_number": pr.number, "head_sha": pr.head_sha, "reconciled": True},
                )
            else:
                self.state.begin_side_effect(
                    idem_key=merge_key,
                    execution_id=exec_id,
                    project_id=project.id,
                    issue_number=issue.number,
                    action="merge_pr",
                    now=ts_now,
                )
                merged_ok = self.github.merge_pr(
                    project.repo,
                    pr.number,
                    expected_head_sha=pr.head_sha,
                )
                if not merged_ok:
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
                        reason="github_merge_failed_or_head_sha_changed",
                        pr_number=pr.number,
                        merged=False,
                        policy_decision=decision,
                    )
                self.state.commit_side_effect(
                    idem_key=merge_key,
                    result={"pr_number": pr.number, "head_sha": pr.head_sha, "reconciled": False},
                )

            dep_outcome: DeploymentOutcome | None = None
            if execute_production_deploy and workspace is not None:
                dep_outcome = self.deployments.deploy_production(
                    workspace=workspace,
                    project=project,
                    issue_number=issue.number,
                    head_sha=pr.head_sha,
                    approval=approval,
                    deploy_credentials_env=deploy_credentials_env,
                    now=ts_now,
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
            self._transition_issue_stage(
                project=project,
                issue=issue,
                workflow_name=workflow_name,
                current_stage_id=stage.id,
                next_stage_id=next_stage,
            )
            if next_stage == "completed":
                self.github.close_issue(project.repo, issue.number, reason="completed")

            lead_time = max(0.0, ts_now - issue.created_at)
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
                    completed_at=ts_now,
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

        # --- Gate 4: Worker stage finalization -------------------------------
        if result is None:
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
                reason="missing_worker_execution_result",
            )

        res = result

        # Monotonic risk escalation enforcement
        if res.proposed_risk:
            try:
                new_risk = escalate_risk(selection.risk_level, res.proposed_risk, actor_role=role)
                issue.declared_risk = new_risk
                self.github.add_labels(project.repo, issue.number, [f"risk:{new_risk}"])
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
                now=ts_now,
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
                    completed_at=ts_now,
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
        if run_validation and workspace is not None and role in ("tests", "dev"):
            val_ok, val_steps = self.workspaces.bootstrap_and_validate(workspace=workspace, project=project)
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

        # Enforce commit guard BEFORE pushing or creating/updating PR!
        pr: GitHubPullRequest | None = self.github.get_pr_for_issue(project.repo, issue.number)
        if res.changed_files or res.commits:
            commits_to_check = (
                list(res.commits)
                if res.commits
                else [
                    CommitRecord(
                        sha=res.head_sha,
                        role=res.commit_role or role,
                        subject=res.commit_subject or f"{role}: update for #{issue.number}",
                        files=res.changed_files,
                    )
                ]
            )
            guard_res = evaluate_commits(
                commits_to_check,
                project=project,
                config=self.config,
                branch_name=branch_name,
            )
            if not guard_res.passed:
                reasons = ", ".join(f"{v.file}:{v.reason}" for v in guard_res.violations)
                self._transition_issue_stage(
                    project=project,
                    issue=issue,
                    workflow_name=workflow_name,
                    current_stage_id=stage.id,
                    next_stage_id="blocked",
                )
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
                        completed_at=ts_now,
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

            # Push verified branch to real remote before opening/updating PR
            if workspace is not None and (workspace / ".git").exists() and res.head_sha:
                pushed_ok = push_workspace_branch(workspace, branch_name)
                if not pushed_ok:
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
                        reason=f"git_push_failed:{branch_name}",
                    )

            pr_key = f"pr_update:{project.id}:{issue.number}:{stage.id}:{res.head_sha or ','.join(res.changed_files)}"
            pr = self._upsert_pr_reconciled(
                project=project,
                issue=issue,
                pr_key=pr_key,
                execution_id=exec_id,
                branch_name=branch_name,
                workflow_name=workflow_name,
                changed_files=list(res.changed_files),
                diff_lines=res.diff_lines,
                commit=commits_to_check[-1],
                draft=(role != "dev"),
                now=ts_now,
            )

        # Strict 3-state structured review verdict handling (`approved` | `changes_requested` | `inconclusive`)
        if role in REVIEW_ROLES:
            verdict = (res.review_verdict or "").strip().lower()
            if verdict not in VALID_REVIEW_VERDICTS:
                verdict = "inconclusive"

            if verdict == "inconclusive":
                # Fail-closed: empty/ambiguous/malformed review NEVER advances!
                self.github.add_labels(project.repo, issue.number, ["factory:needs-human"])
                self.state.mark_task_state(
                    project.id, issue.number, stage.id, "blocked", "review_verdict_inconclusive"
                )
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
                        completed_at=ts_now,
                        outcome="blocked",
                        retry_count=retry_count,
                        failure_reason="review_verdict_inconclusive",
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
                    status="needs_human",
                    next_stage=stage.id,
                    reason="review_verdict_inconclusive",
                    pr_number=pr.number if pr else None,
                )
            transition_outcome = "success" if verdict == "approved" else "reject"
        else:
            transition_outcome = "success"

        # Record verifiable SHA-bound stage attestations ONLY when explicitly approved!
        attestation_type = STAGE_TO_ATTESTATION_TYPE.get(stage.id)
        if attestation_type and pr is not None and pr.head_sha:
            self.state.record_stage_attestation(
                project_id=project.id,
                issue_number=issue.number,
                stage_type=attestation_type,
                artifact_sha=pr.head_sha,
                execution_id=exec_id,
                role=role,
                outcome="passed" if transition_outcome == "success" else "failed",
                secret_key=self._approval_secret,
                now=ts_now,
            )

        # Transition workflow stage durably on GitHub labels!
        next_stage, escalated = self.workflows.transition(
            workflow_name=workflow_name,
            current_stage=stage.id,
            outcome=transition_outcome,
            loop_count=retry_count,
        )
        self._transition_issue_stage(
            project=project,
            issue=issue,
            workflow_name=workflow_name,
            current_stage_id=stage.id,
            next_stage_id=next_stage,
        )

        # Two-phase reconciled GitHub comment
        comment_key = f"comment:{project.id}:{issue.number}:{stage.id}:{next_stage}"
        self._post_comment_reconciled(
            project=project,
            issue=issue,
            comment_key=comment_key,
            execution_id=exec_id,
            body=f"### {role} — {stage.id}\n{res.output}\nNext stage: `{next_stage}`",
            author=role,
            now=ts_now,
        )

        if next_stage == "completed":
            self.github.close_issue(project.repo, issue.number, reason="completed")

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
                completed_at=ts_now,
                outcome="completed" if next_stage == "completed" else ("escalated" if escalated else "success"),
                retry_count=retry_count,
                failure_reason="",
                human_interventions=1 if escalated else 0,
                input_tokens=res.input_tokens,
                output_tokens=res.output_tokens,
                usage_source=res.usage_source,
                cost_usd=res.cost_usd,
                cost_status=res.cost_status,
                lead_time_seconds=(ts_now - issue.created_at) if next_stage == "completed" else None,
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

    def execute_stage(
        self,
        task: ScheduledTask,
        *,
        run_validation: bool = False,
        execute_production_deploy: bool = False,
        deploy_credentials_env: dict[str, str] | None = None,
        now: float | None = None,
    ) -> StageRunOutcome:
        """Execute a claimed stage in an isolated workspace and delegate to unified `finalize_stage()`."""
        ts_start = time.time() if now is None else now
        project = task.project
        issue = task.issue
        workflow_name = task.selection.workflow
        stage = self.workflows.get_stage(workflow_name, task.stage)
        role = stage.role
        exec_id = task.lease.execution_id
        branch_name = f"factory/{issue.number}-task"

        self.state.heartbeat(exec_id, self.config.scheduling.lease_ttl_seconds, now=ts_start)

        with self.workspaces.ephemeral_workspace(
            execution_id=exec_id,
            project=project,
            branch_name=branch_name,
        ) as ws:
            res: ExecutionResult | None = None
            if not stage.requires_approval and stage.id not in ("ci", "merge", "release", "controlled_deployment"):
                safe_body = sanitize_untrusted_content(issue.body or "", source_label="github_issue")
                prompt = (
                    f"Project: {project.name} ({project.repo})\n"
                    f"Workflow: {workflow_name} | Stage: {stage.id} | Role: {role}\n"
                    f"Issue #{issue.number}: {issue.title}\n"
                    f"{safe_body.wrapped_text}\n"
                )
                if role in REVIEW_ROLES:
                    prompt += (
                        "\nYou MUST end your review with an explicit structured verdict line:\n"
                        "FACTORY_VERDICT: approved | changes_requested | inconclusive\n"
                    )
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

            return self.finalize_stage(
                lease=task.lease,
                project=project,
                issue=issue,
                result=res,
                workspace=ws,
                run_validation=run_validation,
                execute_production_deploy=execute_production_deploy,
                deploy_credentials_env=deploy_credentials_env,
                now=(ts_start + 0.2) if now is not None else None,
            )

    def tick(
        self,
        *,
        max_workers: int | None = None,
        run_validation: bool = False,
        now: float | None = None,
    ) -> list[StageRunOutcome]:
        """Run one recovery + multi-project scheduling + parallel execution tick."""
        self.recover_abandoned(now=now)
        tasks = self.scheduler.schedule_batch(max_workers=max_workers, now=now)
        if len(tasks) <= 1:
            return [self.execute_stage(t, run_validation=run_validation, now=now) for t in tasks]

        with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            futures = [
                pool.submit(self.execute_stage, t, run_validation=run_validation, now=now)
                for t in tasks
            ]
            return [f.result() for f in futures]
