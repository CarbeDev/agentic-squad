"""Modular continuous product operations and event ingestion pipeline.

Provides a generic contract ready for future optional integrations:
  - PostHog / product analytics
  - Error monitoring platforms
  - User feedback channels
  - GitHub security alerts / Dependabot / CI/CD failures

Includes a working, demonstrable GitHub-native event source that requires zero
external SaaS credentials. Converts events into deduplicated, severity-classified,
evidence-backed work items with project association and human escalation when needed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import time
from typing import Any, Protocol

from factory.github_adapter import GitHubClient, GitHubIssue
from factory.notifications import NotificationEvent, SafeNotificationDispatcher
from factory.policy import sanitize_untrusted_content
from factory.registry import ProjectRegistry
from factory.state import StateStore


SEVERITY_TO_PRIORITY = {
    "critical": 95,
    "high": 80,
    "medium": 55,
    "low": 30,
}

SEVERITY_TO_RISK = {
    "critical": "critical",
    "high": "high",
    "medium": "medium",
    "low": "low",
}


@dataclass(frozen=True)
class NormalizedEvent:
    source: str                 # e.g. github_security | github_dependabot | github_ci | github_feedback | posthog | error_monitor
    event_id: str
    project_id: str
    title: str
    summary: str
    severity: str = "medium"    # low | medium | high | critical
    category: str = "bug"       # bug | security | incident | feedback | dependency | analytics
    evidence: tuple[str, ...] = field(default_factory=tuple)
    sensitive_domains: tuple[str, ...] = field(default_factory=tuple)
    dedup_key: str = ""
    raw_metadata: dict[str, Any] = field(default_factory=dict)

    def fingerprint(self) -> str:
        basis = self.dedup_key or f"{self.source}:{self.project_id}:{self.category}:{self.title.strip().lower()}"
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True)
class IngestionOutcome:
    event_fingerprint: str
    status: str  # created | duplicate | unknown_project
    issue_number: int | None = None
    escalated: bool = False
    reason: str = ""


class EventSource(Protocol):
    name: str

    def poll(self) -> list[NormalizedEvent]: ...


class GitHubNativeEventSource:
    """Demonstrable GitHub-native event source (security alerts, Dependabot, CI failures, feedback)."""

    name = "github_native"

    def __init__(self, raw_events: list[dict[str, Any]]) -> None:
        self._raw = list(raw_events)

    def poll(self) -> list[NormalizedEvent]:
        events: list[NormalizedEvent] = []
        for idx, item in enumerate(self._raw):
            kind = str(item.get("kind") or "feedback").lower()
            severity = str(item.get("severity") or ("critical" if kind == "security_alert" else "medium")).lower()
            if severity not in SEVERITY_TO_PRIORITY:
                severity = "medium"
            domains: tuple[str, ...] = ("security_policy",) if kind == "security_alert" else ()
            category = {
                "security_alert": "security",
                "dependabot": "dependency",
                "ci_failure": "bug",
                "feedback": "feedback",
            }.get(kind, "bug")
            events.append(
                NormalizedEvent(
                    source=f"github_{kind}",
                    event_id=str(item.get("id") or f"gh-{idx + 1}"),
                    project_id=str(item["project_id"]),
                    title=str(item["title"]),
                    summary=str(item.get("summary") or ""),
                    severity=severity,
                    category=category,
                    evidence=tuple(str(e) for e in (item.get("evidence") or [])),
                    sensitive_domains=domains,
                    dedup_key=str(item.get("dedup_key") or ""),
                    raw_metadata=dict(item),
                )
            )
        return events


class EventIngestionPipeline:
    """Controlled pipeline turning external/GitHub events into prioritized backlog items."""

    def __init__(
        self,
        *,
        registry: ProjectRegistry,
        state: StateStore,
        github: GitHubClient,
        notifier: SafeNotificationDispatcher | None = None,
    ) -> None:
        self._registry = registry
        self._state = state
        self._github = github
        self._notifier = notifier

    def ingest_event(self, event: NormalizedEvent, now: float | None = None) -> IngestionOutcome:
        ts = time.time() if now is None else now
        fp = event.fingerprint()

        try:
            project = self._registry.get(event.project_id)
        except KeyError:
            return IngestionOutcome(
                event_fingerprint=fp,
                status="unknown_project",
                reason=f"Project {event.project_id!r} not found in registry",
            )

        if self._state.is_event_ingested(fp):
            return IngestionOutcome(
                event_fingerprint=fp,
                status="duplicate",
                reason="Event fingerprint already ingested",
            )

        # Isolate untrusted external event content
        safe_summary = sanitize_untrusted_content(event.summary, source_label=event.source)
        severity = event.severity if event.severity in SEVERITY_TO_PRIORITY else "medium"
        priority = SEVERITY_TO_PRIORITY[severity]
        risk = SEVERITY_TO_RISK[severity]

        labels = [f"source:{event.source}", f"risk:{risk}"]
        issue_type = "bug"
        if event.category == "security" or severity == "critical":
            labels.append("type:security")
            issue_type = "security"
        elif event.category == "incident":
            labels.append("type:incident")
            issue_type = "incident"
        elif event.category == "bug":
            labels.append("type:bug")
            issue_type = "bug"
        else:
            labels.append("factory:intake")
            issue_type = "feature"

        evidence_block = "\n".join(f"- {e}" for e in event.evidence) if event.evidence else "- (none provided)"
        body = (
            f"### Automated Event Ingestion\n"
            f"- **Source:** `{event.source}` (`{event.event_id}`)\n"
            f"- **Severity:** `{severity}`\n"
            f"- **Fingerprint:** `{fp}`\n\n"
            f"#### Evidence\n{evidence_block}\n\n"
            f"#### Untrusted Event Details\n{safe_summary.wrapped_text}\n"
        )

        issue: GitHubIssue = self._github.create_issue(
            project.repo,
            title=event.title,
            body=body,
            labels=labels,
            issue_type=issue_type,
            declared_risk=risk,
            priority=priority,
            sensitive_domains=list(event.sensitive_domains),
        )

        self._state.record_ingested_event(
            fingerprint=fp,
            source=event.source,
            project_id=project.id,
            severity=severity,
            issue_number=issue.number,
            payload={"event_id": event.event_id, "title": event.title},
            now=ts,
        )

        escalated = severity == "critical" or event.category == "security"
        if escalated and self._notifier is not None:
            self._notifier.notify(
                NotificationEvent(
                    event_type="critical_failure" if event.category != "security" else "approval_request",
                    title=f"[{project.name}] Critical event ingested (#{issue.number})",
                    message=f"Source `{event.source}` triggered `{event.title}` (severity={severity}).",
                    severity="critical",
                    project_id=project.id,
                )
            )

        return IngestionOutcome(
            event_fingerprint=fp,
            status="created",
            issue_number=issue.number,
            escalated=escalated,
            reason="Proposed work item created in project backlog",
        )

    def run_source(self, source: EventSource, now: float | None = None) -> list[IngestionOutcome]:
        return [self.ingest_event(ev, now=now) for ev in source.poll()]
