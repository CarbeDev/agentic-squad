"""Organization-wide dynamic scheduler for CarbeTech Factory.

Allocates shared execution workers dynamically across all registered projects
rather than duplicating a full squad per repository. Enforces:
  - Global emergency stop
  - Project enabled & pause/resume status
  - Global concurrency limit & per-project concurrency limits
  - Task & project priorities
  - Fairness across projects with anti-starvation wait-time aging
  - Intra-project and cross-project dependency resolution
  - Budget caps and retry backoff windows
"""
from __future__ import annotations

from dataclasses import dataclass
import time

from factory.config import FactoryConfig, ProjectConfig
from factory.github_adapter import GitHubClient, GitHubIssue
from factory.policy import PolicyEngine
from factory.registry import ProjectRegistry
from factory.state import Lease, StateStore
from factory.workflows import WorkflowEngine, WorkflowSelection


@dataclass(frozen=True)
class ScheduledTask:
    project: ProjectConfig
    issue: GitHubIssue
    selection: WorkflowSelection
    stage: str
    role: str
    score: float
    lease: Lease


class OrganizationScheduler:
    """Dynamic fair scheduler across CarbeTech's multi-project portfolio."""

    def __init__(
        self,
        *,
        config: FactoryConfig,
        registry: ProjectRegistry,
        state: StateStore,
        workflows: WorkflowEngine,
        policy: PolicyEngine,
        github: GitHubClient,
    ) -> None:
        self._config = config
        self._registry = registry
        self._state = state
        self._workflows = workflows
        self._policy = policy
        self._github = github

    def _dependencies_satisfied(self, project: ProjectConfig, issue: GitHubIssue) -> bool:
        for dep in issue.depends_on:
            if dep.startswith("#"):
                dep_repo = project.repo
                dep_num = int(dep[1:])
            elif "#" in dep:
                dep_proj_id, num_str = dep.split("#", 1)
                try:
                    dep_proj = self._registry.get(dep_proj_id)
                except KeyError:
                    return False
                dep_repo = dep_proj.repo
                dep_num = int(num_str)
            else:
                continue

            dep_issue = self._github.get_issue(dep_repo, dep_num)
            if dep_issue is None or dep_issue.state != "closed":
                return False
        return True

    def _score_candidate(
        self,
        *,
        project: ProjectConfig,
        issue: GitHubIssue,
        dispatch_counts: dict[str, int],
        project_active: int,
        now: float,
    ) -> float:
        """Compute fair priority score with anti-starvation aging."""
        base_priority = project.priority * 0.6 + issue.priority * 0.4
        wait_minutes = max(0.0, (now - issue.created_at) / 60.0)
        aging_unit = max(1.0, float(self._config.scheduling.fairness_aging_minutes))
        # Starvation prevention: long-waiting issues gain unbounded priority over time
        aging_bonus = (wait_minutes / aging_unit) * 15.0
        # Fairness across projects: penalize projects already holding active workers or high dispatch count
        fairness_penalty = project_active * 25.0 + dispatch_counts.get(project.id, 0) * 2.0
        return base_priority + aging_bonus - fairness_penalty

    def discover_candidates(
        self,
        now: float | None = None,
        *,
        role: str | None = None,
    ) -> list[tuple[float, ProjectConfig, GitHubIssue, WorkflowSelection, str, str]]:
        """Discover all eligible tasks across active projects without claiming them.

        When `role` is provided (e.g., from an Orca bot automation precheck),
        only candidates whose current workflow stage targets that role are returned.
        """
        ts = time.time() if now is None else now
        if self._config.scheduling.emergency_stop or self._state.is_emergency_stopped():
            return []

        if len(self._state.active_leases(now=ts)) >= self._config.scheduling.global_max_concurrency:
            return []

        org_spent = self._state.daily_cost_usd(now=ts)
        dispatch_counts = self._state.get_project_dispatch_counts()
        candidates: list[tuple[float, ProjectConfig, GitHubIssue, WorkflowSelection, str, str]] = []

        for project in self._registry.active_projects():
            proj_active = self._state.active_count_for_project(project.id, now=ts)
            if proj_active >= project.max_concurrency:
                continue

            proj_spent = self._state.daily_cost_usd(project_id=project.id, now=ts)
            for issue in self._github.list_open_issues(project.repo):
                if "factory:blocked" in issue.labels or "factory:failed" in issue.labels or "factory:released" in issue.labels:
                    continue
                if "factory:needs-human" in issue.labels and "human:go" not in issue.labels:
                    continue
                if not self._dependencies_satisfied(project, issue):
                    continue

                task_spent = self._state.task_cost_usd(project.id, issue.number)
                budget_ok, _, _ = self._policy.evaluate_budget(
                    project=project,
                    org_spent_today_usd=org_spent,
                    project_spent_today_usd=proj_spent,
                    task_spent_usd=task_spent,
                )
                if not budget_ok:
                    continue

                selection = self._workflows.select_workflow(
                    project=project,
                    issue_type=issue.issue_type,
                    labels=issue.labels,
                    declared_risk=issue.declared_risk,
                    sensitive_domains=issue.sensitive_domains,
                    touched_paths=issue.touched_paths,
                )
                stage_from_labels = self._workflows.resolve_stage_from_labels(selection.workflow, issue.labels)
                stage_id = stage_from_labels or issue.stage or selection.initial_stage
                if stage_id in ("completed", "blocked", "failed"):
                    continue
                stage = self._workflows.get_stage(selection.workflow, stage_id)
                if role is not None and stage.role != role:
                    continue

                retry = self._state.get_retry_state(project.id, issue.number, stage.id)
                if retry:
                    if retry.state in ("blocked", "failed", "escalated"):
                        continue
                    if retry.next_retry_at > ts:
                        continue

                score = self._score_candidate(
                    project=project,
                    issue=issue,
                    dispatch_counts=dispatch_counts,
                    project_active=proj_active,
                    now=ts,
                )
                candidates.append((score, project, issue, selection, stage.id, stage.role))

        candidates.sort(key=lambda c: (-c[0], c[2].created_at, c[1].id, c[2].number))
        return candidates

    def has_eligible_work(
        self,
        *,
        role: str | None = None,
        now: float | None = None,
    ) -> tuple[bool, dict[str, object] | None]:
        """Fast deterministic check for Orca automation `precheck` hooks."""
        cands = self.discover_candidates(now=now, role=role)
        if not cands:
            return False, None
        score, project, issue, selection, stage_id, stage_role = cands[0]
        return True, {
            "project_id": project.id,
            "repo": project.repo,
            "issue_number": issue.number,
            "workflow": selection.workflow,
            "risk_level": selection.risk_level,
            "stage": stage_id,
            "role": stage_role,
            "score": round(score, 3),
        }

    def claim_next(
        self,
        *,
        worker_id: str,
        role: str | None = None,
        now: float | None = None,
    ) -> ScheduledTask | None:
        """Select and atomically claim the single highest-scoring eligible task."""
        ts = time.time() if now is None else now
        if self._config.scheduling.emergency_stop or self._state.is_emergency_stopped():
            return None

        for score, project, issue, selection, stage_id, stage_role in self.discover_candidates(now=ts, role=role):
            lease = self._state.claim_task(
                project_id=project.id,
                issue_number=issue.number,
                worker_id=worker_id,
                role=stage_role,
                workflow=selection.workflow,
                stage=stage_id,
                ttl_seconds=self._config.scheduling.lease_ttl_seconds,
                global_max_concurrency=self._config.scheduling.global_max_concurrency,
                project_max_concurrency=project.max_concurrency,
                now=ts,
            )
            if lease is not None:
                return ScheduledTask(
                    project=project,
                    issue=issue,
                    selection=selection,
                    stage=stage_id,
                    role=stage_role,
                    score=score,
                    lease=lease,
                )
        return None

    def schedule_batch(self, *, max_workers: int | None = None, now: float | None = None) -> list[ScheduledTask]:
        """Claim up to `max_workers` eligible tasks across projects respecting all concurrency & fairness rules."""
        ts = time.time() if now is None else now
        limit = max_workers if max_workers is not None else self._config.scheduling.global_max_concurrency
        claimed: list[ScheduledTask] = []
        for idx in range(limit):
            task = self.claim_next(worker_id=f"worker-pool-{idx + 1}", now=ts)
            if task is None:
                break
            claimed.append(task)
        return claimed
