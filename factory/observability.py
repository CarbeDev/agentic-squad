"""Structured execution observability, operational metrics, and Burnary-compatible export.

Tracks actual vs. estimated vs. unknown token usage and monetary costs without
fabricating unknown values or making Burnary a runtime dependency.
"""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import time
from typing import Any

from factory.config import FactoryConfig
from factory.environment import redact_secrets
from factory.state import ExecutionRecord, StateStore


def execution_record_to_burnary_event(rec: ExecutionRecord, *, org_id: str) -> dict[str, Any]:
    """Convert an ExecutionRecord into a Burnary-compatible machine-readable event."""
    duration = (
        round(rec.completed_at - rec.started_at, 3)
        if rec.completed_at is not None
        else None
    )
    return {
        "schema_version": "1.0",
        "organization_id": org_id,
        "execution_id": rec.execution_id,
        "project_id": rec.project_id,
        "issue_number": rec.issue_number,
        "workflow": rec.workflow,
        "stage": rec.stage,
        "agent_role": rec.role,
        "provider": rec.provider,
        "model": rec.model,
        "started_at": rec.started_at,
        "completed_at": rec.completed_at,
        "duration_seconds": duration,
        "outcome": rec.outcome,
        "retry_count": rec.retry_count,
        "failure_reason": redact_secrets(rec.failure_reason),
        "human_interventions": rec.human_interventions,
        "usage": {
            "input_tokens": rec.input_tokens,
            "output_tokens": rec.output_tokens,
            "source": rec.usage_source,  # actual | estimated | unknown
        },
        "cost": {
            "usd": rec.cost_usd,          # null when unknown
            "status": rec.cost_status,    # actual | estimated | unknown
        },
        "lead_time_seconds": rec.lead_time_seconds,
    }


def compute_metrics(
    records: list[ExecutionRecord],
    *,
    active_workers: int = 0,
    global_max_concurrency: int = 6,
) -> dict[str, Any]:
    """Compute organization-level or project-level operational metrics."""
    total = len(records)
    completed_tasks = sum(1 for r in records if r.outcome in ("completed", "merged", "released"))
    failed_tasks = sum(1 for r in records if r.outcome == "failed")
    blocked_tasks = sum(1 for r in records if r.outcome in ("blocked", "escalated", "needs_human"))

    durations = [
        r.completed_at - r.started_at
        for r in records
        if r.completed_at is not None and r.completed_at >= r.started_at
    ]
    avg_duration = round(sum(durations) / len(durations), 3) if durations else None

    lead_times = [r.lead_time_seconds for r in records if r.lead_time_seconds is not None]
    avg_lead_time = round(sum(lead_times) / len(lead_times), 3) if lead_times else None

    actual_cost_usd = round(sum(r.cost_usd for r in records if r.cost_usd is not None and r.cost_status == "actual"), 6)
    estimated_cost_usd = round(sum(r.cost_usd for r in records if r.cost_usd is not None and r.cost_status == "estimated"), 6)
    unknown_cost_records = sum(1 for r in records if r.cost_usd is None or r.cost_status == "unknown")
    known_cost_total = actual_cost_usd + estimated_cost_usd

    cost_per_completed: float | None
    if completed_tasks > 0 and unknown_cost_records == 0:
        cost_per_completed = round(known_cost_total / completed_tasks, 6)
    elif completed_tasks > 0 and known_cost_total > 0:
        cost_per_completed = round(known_cost_total / completed_tasks, 6)
    else:
        cost_per_completed = None

    interventions = sum(r.human_interventions for r in records)
    human_intervention_rate = round(interventions / total, 4) if total else 0.0

    pr_reviews = [r for r in records if r.role in ("review", "gatekeeper", "release")]
    pr_accepted = sum(1 for r in pr_reviews if r.outcome in ("success", "completed", "merged", "released"))
    pr_acceptance_rate = round(pr_accepted / len(pr_reviews), 4) if pr_reviews else None

    retried = sum(1 for r in records if r.retry_count > 0)
    retry_rate = round(retried / total, 4) if total else 0.0

    utilization = round(active_workers / max(1, global_max_concurrency), 4)

    return {
        "total_executions": total,
        "completed_tasks": completed_tasks,
        "failed_tasks": failed_tasks,
        "blocked_tasks": blocked_tasks,
        "average_lead_time_seconds": avg_lead_time,
        "average_execution_duration_seconds": avg_duration,
        "cost_summary": {
            "actual_usd": actual_cost_usd,
            "estimated_usd": estimated_cost_usd,
            "unknown_cost_records": unknown_cost_records,
            "cost_per_completed_task_usd": cost_per_completed,
        },
        "human_intervention_rate": human_intervention_rate,
        "pr_acceptance_rate": pr_acceptance_rate,
        "retry_rate": retry_rate,
        "worker_utilization": utilization,
    }


class MetricsCollector:
    """Persists execution records and produces org/project metrics and Burnary exports."""

    def __init__(self, *, config: FactoryConfig, state: StateStore) -> None:
        self._config = config
        self._state = state
        self._org_id = str(config.organization["id"])

    def record(self, rec: ExecutionRecord) -> None:
        safe_rec = ExecutionRecord(
            execution_id=rec.execution_id,
            project_id=rec.project_id,
            issue_number=rec.issue_number,
            workflow=rec.workflow,
            stage=rec.stage,
            role=rec.role,
            provider=rec.provider,
            model=rec.model,
            started_at=rec.started_at,
            completed_at=rec.completed_at,
            outcome=rec.outcome,
            retry_count=rec.retry_count,
            failure_reason=redact_secrets(rec.failure_reason),
            human_interventions=rec.human_interventions,
            input_tokens=rec.input_tokens,
            output_tokens=rec.output_tokens,
            usage_source=rec.usage_source,
            cost_usd=rec.cost_usd,
            cost_status=rec.cost_status,
            lead_time_seconds=rec.lead_time_seconds,
        )
        self._state.record_execution(safe_rec)

        burnary_cfg = (self._config.observability.get("burnary_export") or {})
        if burnary_cfg.get("enabled", False):
            out_path = self._config.resolve_path(
                str(burnary_cfg.get("output_file") or ".factory-state/metrics/burnary-events.jsonl")
            )
            out_path.parent.mkdir(parents=True, exist_ok=True)
            event = execution_record_to_burnary_event(safe_rec, org_id=self._org_id)
            with out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, sort_keys=True) + "\n")

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        ts = time.time() if now is None else now
        all_recs = self._state.list_executions()
        active_leases = self._state.active_leases(now=ts)

        per_project: dict[str, Any] = {}
        for pid, proj in sorted(self._config.projects.items()):
            p_recs = [r for r in all_recs if r.project_id == pid]
            p_active = sum(1 for l in active_leases if l.project_id == pid)
            per_project[pid] = compute_metrics(
                p_recs,
                active_workers=p_active,
                global_max_concurrency=proj.max_concurrency,
            )

        return {
            "generated_at": ts,
            "organization_id": self._org_id,
            "organization": compute_metrics(
                all_recs,
                active_workers=len(active_leases),
                global_max_concurrency=self._config.scheduling.global_max_concurrency,
            ),
            "projects": per_project,
        }

    def export_burnary_jsonl(self, destination: str | Path) -> int:
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        recs = self._state.list_executions()
        with dest.open("w", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(execution_record_to_burnary_event(r, org_id=self._org_id), sort_keys=True) + "\n")
        return len(recs)
