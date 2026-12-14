"""Fault-tolerant communication and reporting adapter (Agora / Mattermost).

Agora is strictly a communication interface — NEVER the orchestration engine.
A Mattermost outage or webhook failure is caught, recorded, and NEVER interrupts
production execution.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import time
from typing import Any, Protocol
import urllib.request

from factory.environment import redact_secrets


@dataclass(frozen=True)
class NotificationEvent:
    event_type: str  # daily_report | blocked_task | critical_failure | approval_request | budget_alert | release_completed | incident_summary
    title: str
    message: str
    severity: str = "info"  # info | warning | critical
    project_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)


class NotificationAdapter(Protocol):
    def send(self, event: NotificationEvent) -> bool: ...


class InMemoryNotificationAdapter:
    """Stores delivered notifications in memory for testing and demos."""

    def __init__(self, *, fail_always: bool = False) -> None:
        self.events: list[NotificationEvent] = []
        self.fail_always = fail_always

    def send(self, event: NotificationEvent) -> bool:
        if self.fail_always:
            raise ConnectionError("Simulated Agora/Mattermost outage")
        self.events.append(event)
        return True


class ConsoleNotificationAdapter:
    """Writes redacted notifications to stdout."""

    def send(self, event: NotificationEvent) -> bool:
        print(f"[{event.severity.upper()}][{event.event_type}] {redact_secrets(event.title)}: {redact_secrets(event.message)}")
        return True


class MattermostWebhookAdapter:
    """Optional Agora (Mattermost) incoming webhook adapter."""

    def __init__(self, *, webhook_url: str | None = None, webhook_url_env: str = "AGORA_WEBHOOK_URL", channel: str = "factory-ops", timeout_seconds: int = 5) -> None:
        self._url = webhook_url or os.environ.get(webhook_url_env, "")
        self._channel = channel
        self._timeout = timeout_seconds

    def send(self, event: NotificationEvent) -> bool:
        if not self._url:
            return False
        text = f"### {redact_secrets(event.title)}\n{redact_secrets(event.message)}"
        payload = json.dumps(
            {
                "channel": self._channel,
                "username": "CarbeTech Factory",
                "text": text,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            self._url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            return 200 <= resp.status < 300


class SafeNotificationDispatcher:
    """Dispatches notifications to configured adapters with strict fault isolation."""

    def __init__(self, adapters: list[NotificationAdapter] | None = None) -> None:
        self._adapters: list[NotificationAdapter] = list(adapters or [])
        self.delivery_errors: list[dict[str, Any]] = []

    def add_adapter(self, adapter: NotificationAdapter) -> None:
        self._adapters.append(adapter)

    def notify(self, event: NotificationEvent) -> bool:
        """Never raises — an Agora outage must never interrupt factory execution."""
        if not self._adapters:
            return True
        all_ok = True
        for adapter in self._adapters:
            try:
                ok = adapter.send(event)
                if not ok:
                    all_ok = False
            except Exception as exc:  # noqa: BLE001 — deliberate fault isolation
                all_ok = False
                self.delivery_errors.append(
                    {
                        "event_type": event.event_type,
                        "adapter": type(adapter).__name__,
                        "error": redact_secrets(str(exc)),
                        "timestamp": time.time(),
                    }
                )
        return all_ok


def build_daily_engineering_report(
    *,
    org_name: str,
    metrics_snapshot: dict[str, Any],
    active_leases: list[Any],
    pending_founder_decisions: list[dict[str, Any]],
    quality_concerns: list[str] | None = None,
    blockers: list[str] | None = None,
) -> NotificationEvent:
    """Build Alexandra's daily engineering report summarizing portfolio operations."""
    org_m = metrics_snapshot.get("organization") or {}
    cost = org_m.get("cost_summary") or {}
    actual = cost.get("actual_usd", 0.0)
    estimated = cost.get("estimated_usd", 0.0)
    unknown_cnt = cost.get("unknown_cost_records", 0)

    lines = [
        f"**Organization:** {org_name}",
        f"- **Completed tasks:** {org_m.get('completed_tasks', 0)}",
        f"- **Work in progress:** {len(active_leases)} active worker lease(s) (utilization: {org_m.get('worker_utilization', 0.0) * 100:.1f}%)",
        f"- **Failed tasks:** {org_m.get('failed_tasks', 0)} | **Blocked tasks:** {org_m.get('blocked_tasks', 0)}",
        f"- **Retry rate:** {org_m.get('retry_rate', 0.0) * 100:.1f}% | **Human intervention rate:** {org_m.get('human_intervention_rate', 0.0) * 100:.1f}%",
        f"- **Costs:** actual=${actual:.4f}, estimated=${estimated:.4f}, unknown_records={unknown_cnt}",
    ]

    if blockers:
        lines.append("\n**Blockers:**")
        lines.extend(f"- {b}" for b in blockers)
    else:
        lines.append("\n**Blockers:** None")

    if quality_concerns:
        lines.append("\n**Quality concerns (Thomas):**")
        lines.extend(f"- {q}" for q in quality_concerns)
    else:
        lines.append("\n**Quality concerns (Thomas):** None")

    if pending_founder_decisions:
        lines.append("\n**Decisions requiring Founder (Kevin):**")
        for d in pending_founder_decisions:
            lines.append(f"- [{d.get('project_id')}] #{d.get('issue_number')}: {d.get('reason')}")
    else:
        lines.append("\n**Decisions requiring Founder (Kevin):** None")

    return NotificationEvent(
        event_type="daily_report",
        title=f"{org_name} — Daily Engineering Report (Alexandra)",
        message="\n".join(lines),
        severity="warning" if (blockers or pending_founder_decisions) else "info",
        metadata={
            "completed_tasks": org_m.get("completed_tasks", 0),
            "active_workers": len(active_leases),
            "pending_founder_decisions": len(pending_founder_decisions),
        },
    )
