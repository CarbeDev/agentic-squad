"""Unified CLI for CarbeTech Factory (`python3 -m factory` / `carbetech-factory`)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets
import sys
import tempfile

from factory.config import ConfigError, load_factory_config
from factory.github_adapter import GhCliGitHubClient, InMemoryGitHubClient
from factory.guard import evaluate_commits, read_git_commits
from factory.ingestion import EventIngestionPipeline, GitHubNativeEventSource
from factory.notifications import (
    ConsoleNotificationAdapter,
    MattermostWebhookAdapter,
    SafeNotificationDispatcher,
    build_daily_engineering_report,
)
from factory.observability import MetricsCollector
from factory.organization import Organization
from factory.policy import create_verified_approval, resolve_approval_secret
from factory.providers import MockProviderBackend
from factory.registry import ProjectRegistry
from factory.render_org import render_organization
from factory.runtime import FactoryRuntime
from factory.state import StateStore


def _cmd_validate(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    org = Organization(cfg)
    payload = {
        "valid": True,
        "organization": org.name,
        "projects": sorted(cfg.projects.keys()),
        "workflows": sorted(cfg.workflows["workflows"].keys()),
        "global_max_concurrency": cfg.scheduling.global_max_concurrency,
        "default_policy_decision": cfg.policies["default_decision"],
    }
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_render(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    repo_root = Path(args.repo_root).resolve()
    manifest = render_organization(cfg, repo_root=repo_root, out_dir=Path(args.out))
    print(json.dumps(manifest, indent=2))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    state = StateStore(cfg.resolve_path(cfg.runtime.state_db_path))
    reg = ProjectRegistry(cfg, state_store=state)
    collector = MetricsCollector(config=cfg, state=state)
    snap = collector.snapshot()
    leases = state.active_leases()
    out = {
        "organization": cfg.organization["name"],
        "emergency_stop": state.get_emergency_stop(),
        "active_projects": [p.id for p in reg.active_projects()],
        "paused_projects": [p.id for p in reg.list_projects() if reg.is_paused(p.id)],
        "active_leases": len(leases),
        "blocked_tasks": snap["organization"]["blocked_tasks"],
        "metrics": snap["organization"],
    }
    print(json.dumps(out, indent=2))
    return 0


def _cmd_pause(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    state = StateStore(cfg.resolve_path(cfg.runtime.state_db_path))
    reg = ProjectRegistry(cfg, state_store=state)
    reg.pause(args.project, reason=args.reason, actor=args.actor)
    print(f"Paused project {args.project!r} (reason: {args.reason or 'none'}).")
    return 0


def _cmd_resume(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    state = StateStore(cfg.resolve_path(cfg.runtime.state_db_path))
    reg = ProjectRegistry(cfg, state_store=state)
    reg.resume(args.project, actor=args.actor)
    print(f"Resumed project {args.project!r}.")
    return 0


def _cmd_stop(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    state = StateStore(cfg.resolve_path(cfg.runtime.state_db_path))
    state.set_emergency_stop(True, reason=args.reason, actor=args.actor)
    print(f"GLOBAL EMERGENCY STOP ACTIVATED (reason: {args.reason or 'manual stop'}).")
    return 0


def _cmd_unstop(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    state = StateStore(cfg.resolve_path(cfg.runtime.state_db_path))
    state.set_emergency_stop(False, reason="cleared", actor=args.actor)
    print("Global emergency stop cleared.")
    return 0


def _cmd_policy_check(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    reg = ProjectRegistry(cfg)
    project = reg.get(args.project) if args.project else reg.get(cfg.self_management.project_id)
    commits = read_git_commits(args.repo_dir, args.base_ref, args.head_ref)
    res = evaluate_commits(
        commits,
        project=project,
        config=cfg,
        branch_name=args.branch,
        founder_approved_control_plane=args.founder_approved,
    )
    if res.passed:
        print(f"policy-check PASSED ({len(commits)} commits checked for {project.id}).")
        return 0
    for v in res.violations:
        print(f"VIOLATION {v.sha[:7]} ({v.role}) {v.file}: {v.reason}", file=sys.stderr)
    return 1


def _cmd_metrics(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    state = StateStore(cfg.resolve_path(cfg.runtime.state_db_path))
    collector = MetricsCollector(config=cfg, state=state)
    if args.export_burnary:
        count = collector.export_burnary_jsonl(args.export_burnary)
        print(f"Exported {count} Burnary event(s) to {args.export_burnary}", file=sys.stderr)
    print(json.dumps(collector.snapshot(), indent=2))
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    state = StateStore(cfg.resolve_path(cfg.runtime.state_db_path))
    collector = MetricsCollector(config=cfg, state=state)
    snap = collector.snapshot()
    report = build_daily_engineering_report(
        org_name=cfg.organization["name"],
        metrics_snapshot=snap,
        active_leases=state.active_leases(),
        pending_founder_decisions=[],
    )
    print(f"# {report.title}\n\n{report.message}")
    if args.notify:
        agora_cfg = (cfg.notifications.get("agora") or {})
        dispatcher = SafeNotificationDispatcher()
        if agora_cfg.get("enabled"):
            dispatcher.add_adapter(
                MattermostWebhookAdapter(
                    webhook_url_env=str(agora_cfg.get("webhook_url_env") or "AGORA_WEBHOOK_URL"),
                    channel=str(agora_cfg.get("channel") or "factory-ops"),
                )
            )
        else:
            dispatcher.add_adapter(ConsoleNotificationAdapter())
        dispatcher.notify(report)
    return 0


def _cmd_precheck(args: argparse.Namespace) -> int:
    """Orca automation precheck: exit 0 iff eligible work exists for `--role`."""
    cfg = load_factory_config(args.config)
    secret = resolve_approval_secret()
    github = GhCliGitHubClient()
    runtime = FactoryRuntime(config=cfg, github=github, approval_secret=secret)
    # Recover expired leases opportunistically before checking eligibility
    runtime.recover_abandoned()

    # Check if all configured providers for this role are currently quota-exhausted
    role_cfg = runtime.providers.resolve_role_config(args.role, next(iter(cfg.projects.values())))
    all_specs = (role_cfg.primary,) + role_cfg.fallbacks
    if all(runtime.state.is_provider_exhausted(s.provider) for s in all_specs):
        return 1

    has_work, summary = runtime.scheduler.has_eligible_work(role=args.role)
    if not has_work or summary is None:
        return 1
    print(json.dumps(summary))
    return 0


def _cmd_claim(args: argparse.Namespace) -> int:
    """Atomically claim the next fair eligible task for an Orca bot role."""
    cfg = load_factory_config(args.config)
    secret = resolve_approval_secret()
    github = GhCliGitHubClient()
    runtime = FactoryRuntime(config=cfg, github=github, approval_secret=secret)
    runtime.recover_abandoned()

    task = runtime.scheduler.claim_next(worker_id=args.worker_id, role=args.role)
    if task is None:
        return 1

    rcfg = runtime.providers.resolve_role_config(task.role, task.project)
    payload = {
        "execution_id": task.lease.execution_id,
        "project_id": task.project.id,
        "repo": task.project.repo,
        "issue_number": task.issue.number,
        "issue_title": task.issue.title,
        "workflow": task.selection.workflow,
        "risk_level": task.selection.risk_level,
        "stage": task.stage,
        "role": task.role,
        "provider": rcfg.primary.provider,
        "model": rcfg.primary.model,
        "reasoning_effort": rcfg.primary.reasoning_effort,
        "lease_expires_at": task.lease.expires_at,
        "use_nix": task.project.environment.use_nix,
        "bootstrap_command": task.project.environment.bootstrap_command,
    }
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_heartbeat(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    state = StateStore(cfg.resolve_path(cfg.runtime.state_db_path))
    ok = state.heartbeat(args.execution_id, cfg.scheduling.lease_ttl_seconds)
    return 0 if ok else 1


def _cmd_finalize(args: argparse.Namespace) -> int:
    """Single unified finalization command called by Orca automations after stage work."""
    cfg = load_factory_config(args.config)
    secret = resolve_approval_secret()
    github = GhCliGitHubClient()
    runtime = FactoryRuntime(config=cfg, github=github, approval_secret=secret)

    output_text = args.output or ""
    if args.output_file:
        output_text = Path(args.output_file).read_text(encoding="utf-8")

    ws = Path(args.workspace) if args.workspace else None
    outcome = runtime.finalize_execution(
        execution_id=args.execution_id,
        workspace=ws,
        output_text=output_text,
        verdict=args.verdict,
        failed=args.failed,
        failure_reason=args.failure_reason or "",
        base_sha=args.base_sha or "",
        run_validation=args.validate_workspace,
        execute_production_deploy=args.deploy,
    )
    print(json.dumps(outcome.__dict__, indent=2, default=str))
    return 0 if outcome.status in ("advanced", "completed") else 1


def _cmd_release(args: argparse.Namespace) -> int:
    """Delegate to unified finalization by default; `--force-lease-only` is emergency lease cleanup only."""
    if args.force_lease_only:
        cfg = load_factory_config(args.config)
        state = StateStore(cfg.resolve_path(cfg.runtime.state_db_path))
        ok = state.release_lease(args.execution_id, status=args.status)
        return 0 if ok else 1
    args.workspace = getattr(args, "workspace", "")
    args.output = getattr(args, "output", "")
    args.output_file = getattr(args, "output_file", "")
    args.verdict = getattr(args, "verdict", None)
    args.failed = args.status in ("failed", "blocked")
    args.failure_reason = "" if not args.failed else f"worker_reported_{args.status}"
    args.base_sha = getattr(args, "base_sha", "")
    args.validate_workspace = False
    args.deploy = False
    return _cmd_finalize(args)


def _cmd_tick(args: argparse.Namespace) -> int:
    cfg = load_factory_config(args.config)
    secret = resolve_approval_secret()
    github = GhCliGitHubClient()
    runtime = FactoryRuntime(config=cfg, github=github, approval_secret=secret)
    outcomes = runtime.tick(max_workers=args.max_workers, run_validation=args.validate_workspaces)
    print(json.dumps([o.__dict__ for o in outcomes], indent=2, default=str))
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    """Run a complete deterministic end-to-end multi-project CarbeTech Factory demonstration."""
    cfg = load_factory_config(args.config)
    with tempfile.TemporaryDirectory(prefix="carbetech-factory-demo-") as td:
        td_path = Path(td)
        state = StateStore(td_path / "factory.db")
        github = InMemoryGitHubClient()
        notifier = SafeNotificationDispatcher([ConsoleNotificationAdapter()])
        secret = secrets.token_hex(32)

        runtime = FactoryRuntime(
            config=cfg,
            github=github,
            state=state,
            backend=MockProviderBackend(),
            notifier=notifier,
            approval_secret=secret,
        )

        # 1. Seed multi-project issues across Hailing (Fast Track), Burnary (Bug Fix), Sentinel (Critical)
        hailing = runtime.registry.get("hailing")
        burnary = runtime.registry.get("burnary")
        sentinel = runtime.registry.get("sentinel")

        i_fast = github.create_issue(
            hailing.repo,
            title="Fix typo in onboarding README",
            body="Minor documentation typo.",
            labels=["type:docs", "risk:low"],
            issue_type="docs",
            declared_risk="low",
            priority=70,
        )
        i_bug = github.create_issue(
            burnary.repo,
            title="Fix null cost aggregation when provider omits usage",
            body="Reproduce and add regression test before fixing.",
            labels=["type:bug", "risk:low"],
            issue_type="bug",
            declared_risk="low",
            priority=80,
        )
        i_crit = github.create_issue(
            sentinel.repo,
            title="Rotate Stripe webhook signature verification",
            body="Touches payment verification boundary.",
            labels=["type:security", "risk:critical"],
            issue_type="security",
            declared_risk="critical",
            sensitive_domains=["payments", "auth"],
            priority=95,
        )

        # 2. Demonstrate GitHub-native event ingestion with deduplication
        pipeline = EventIngestionPipeline(
            registry=runtime.registry,
            state=state,
            github=github,
            notifier=notifier,
        )
        source = GitHubNativeEventSource(
            [
                {
                    "id": "ghsa-demo-1",
                    "kind": "dependabot",
                    "project_id": "pivoine",
                    "title": "Bump pyyaml dependency",
                    "summary": "Routine dependency security patch",
                    "severity": "medium",
                    "evidence": ["Dependabot alert #42"],
                    "dedup_key": "pivoine:dependabot:pyyaml",
                },
                {
                    "id": "ghsa-demo-1-dup",
                    "kind": "dependabot",
                    "project_id": "pivoine",
                    "title": "Bump pyyaml dependency",
                    "summary": "Duplicate alert",
                    "severity": "medium",
                    "dedup_key": "pivoine:dependabot:pyyaml",
                },
            ]
        )
        ingest_results = pipeline.run_source(source)

        # 3. Run scheduling ticks until Fast Track + Bug Fix complete and Critical pauses for Founder approval
        for _ in range(12):
            outcomes = runtime.tick(max_workers=4)
            if not outcomes:
                break

        # Verify Critical stopped at human_approval before Founder signed off
        crit_pr = github.get_pr_for_issue(sentinel.repo, i_crit.number)
        assert crit_pr is not None and crit_pr.state == "open", "Critical PR must NOT merge without Founder approval"

        # 4. Founder (Kevin) grants cryptographic SHA-bound approval for Sentinel critical PR
        attestation = create_verified_approval(
            secret_key=secret,
            project_id=sentinel.id,
            issue_number=i_crit.number,
            pr_number=crit_pr.number,
            artifact_sha=crit_pr.head_sha,
            approver_id="kevin",
            approver_role="founder",
            scope="release",
            source="orca_verified_session",
        )
        state.store_approval(attestation.to_dict())
        github.add_labels(sentinel.repo, i_crit.number, ["human:go"])

        # Continue ticks -> Sentinel completes release!
        for _ in range(5):
            outcomes = runtime.tick(max_workers=4)
            if not outcomes:
                break

        burnary_out = td_path / "burnary-demo.jsonl"
        exported = runtime.metrics.export_burnary_jsonl(burnary_out)
        snap = runtime.metrics.snapshot()
        report = build_daily_engineering_report(
            org_name=cfg.organization["name"],
            metrics_snapshot=snap,
            active_leases=state.active_leases(),
            pending_founder_decisions=[],
        )

        summary = {
            "demo": "CarbeTech Factory End-to-End Demonstration",
            "hailing_fast_track_state": github.get_issue(hailing.repo, i_fast.number).state,
            "hailing_fast_track_pr_state": github.get_pr_for_issue(hailing.repo, i_fast.number).state,
            "burnary_bug_fix_state": github.get_issue(burnary.repo, i_bug.number).state,
            "burnary_bug_fix_pr_state": github.get_pr_for_issue(burnary.repo, i_bug.number).state,
            "sentinel_critical_state": github.get_issue(sentinel.repo, i_crit.number).state,
            "sentinel_critical_pr_state": github.get_pr_for_issue(sentinel.repo, i_crit.number).state,
            "ingested_events": [{"status": r.status, "issue_number": r.issue_number} for r in ingest_results],
            "burnary_events_exported": exported,
            "organization_metrics": snap["organization"],
            "daily_report_title": report.title,
        }
        print(json.dumps(summary, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="carbetech-factory", description="CarbeTech Factory CLI")
    sub = p.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Validate declarative organization and project configs")
    p_val.add_argument("--config", default="config")
    p_val.set_defaults(func=_cmd_validate)

    p_ren = sub.add_parser("render", help="Render organization-wide Orca bots, labels, and automations")
    p_ren.add_argument("--config", default="config")
    p_ren.add_argument("--repo-root", default=".")
    p_ren.add_argument("--out", default=".rendered/carbetech-factory")
    p_ren.set_defaults(func=_cmd_render)

    p_st = sub.add_parser("status", help="Show organization status and metrics")
    p_st.add_argument("--config", default="config")
    p_st.add_argument("--json", action="store_true", default=True)
    p_st.set_defaults(func=_cmd_status)

    p_pause = sub.add_parser("pause", help="Pause a registered project")
    p_pause.add_argument("project")
    p_pause.add_argument("--config", default="config")
    p_pause.add_argument("--reason", default="")
    p_pause.add_argument("--actor", default="alexandra")
    p_pause.set_defaults(func=_cmd_pause)

    p_res = sub.add_parser("resume", help="Resume a paused project")
    p_res.add_argument("project")
    p_res.add_argument("--config", default="config")
    p_res.add_argument("--actor", default="alexandra")
    p_res.set_defaults(func=_cmd_resume)

    p_stop = sub.add_parser("stop", help="Activate global emergency stop")
    p_stop.add_argument("--config", default="config")
    p_stop.add_argument("--reason", default="emergency_stop")
    p_stop.add_argument("--actor", default="kevin")
    p_stop.set_defaults(func=_cmd_stop)

    p_unstop = sub.add_parser("unstop", help="Clear global emergency stop")
    p_unstop.add_argument("--config", default="config")
    p_unstop.add_argument("--actor", default="kevin")
    p_unstop.set_defaults(func=_cmd_unstop)

    p_pc = sub.add_parser("policy-check", help="Programmatically check commit lanes, test integrity, and policy paths")
    p_pc.add_argument("--config", default="config")
    p_pc.add_argument("--project", default="")
    p_pc.add_argument("--repo-dir", default=".")
    p_pc.add_argument("--base-ref", required=True)
    p_pc.add_argument("--head-ref", default="HEAD")
    p_pc.add_argument("--branch", default="factory/task")
    p_pc.add_argument("--founder-approved", action="store_true")
    p_pc.set_defaults(func=_cmd_policy_check)

    p_met = sub.add_parser("metrics", help="Show structured operational metrics and optionally export Burnary JSONL")
    p_met.add_argument("--config", default="config")
    p_met.add_argument("--export-burnary", default="")
    p_met.set_defaults(func=_cmd_metrics)

    p_rep = sub.add_parser("report", help="Generate Alexandra's daily engineering report")
    p_rep.add_argument("--config", default="config")
    p_rep.add_argument("--notify", action="store_true")
    p_rep.set_defaults(func=_cmd_report)

    p_pre = sub.add_parser("precheck", help="Orca automation precheck (exit 0 iff eligible work exists for role)")
    p_pre.add_argument("--config", default="config")
    p_pre.add_argument("--role", required=True)
    p_pre.set_defaults(func=_cmd_precheck)

    p_clm = sub.add_parser("claim", help="Atomically claim the next fair eligible task for an Orca bot role")
    p_clm.add_argument("--config", default="config")
    p_clm.add_argument("--role", required=True)
    p_clm.add_argument("--worker-id", default="orca-worker")
    p_clm.set_defaults(func=_cmd_claim)

    p_hb = sub.add_parser("heartbeat", help="Renew an active worker execution lease")
    p_hb.add_argument("--config", default="config")
    p_hb.add_argument("--execution-id", required=True)
    p_hb.set_defaults(func=_cmd_heartbeat)

    p_fin = sub.add_parser(
        "finalize",
        help="Run unified stage finalization (guard, push, PR, SHA attestation, policy, transition, release)",
    )
    p_fin.add_argument("--config", default="config")
    p_fin.add_argument("--execution-id", required=True)
    p_fin.add_argument("--workspace", default="")
    p_fin.add_argument("--base-sha", default="")
    p_fin.add_argument("--output", default="")
    p_fin.add_argument("--output-file", default="")
    p_fin.add_argument("--verdict", choices=["approved", "changes_requested", "inconclusive"], default=None)
    p_fin.add_argument("--failed", action="store_true")
    p_fin.add_argument("--failure-reason", default="")
    p_fin.add_argument("--validate-workspace", action="store_true")
    p_fin.add_argument("--deploy", action="store_true")
    p_fin.set_defaults(func=_cmd_finalize)

    p_rel = sub.add_parser("release", help="Finalize stage (or release lease only with --force-lease-only)")
    p_rel.add_argument("--config", default="config")
    p_rel.add_argument("--execution-id", required=True)
    p_rel.add_argument("--status", default="completed", choices=["completed", "failed", "blocked"])
    p_rel.add_argument("--verdict", choices=["approved", "changes_requested", "inconclusive"], default=None)
    p_rel.add_argument("--workspace", default="")
    p_rel.add_argument("--force-lease-only", action="store_true")
    p_rel.set_defaults(func=_cmd_release)

    p_tick = sub.add_parser("tick", help="Run one live scheduling & execution cycle")
    p_tick.add_argument("--config", default="config")
    p_tick.add_argument("--max-workers", type=int, default=None)
    p_tick.add_argument("--validate-workspaces", action="store_true")
    p_tick.set_defaults(func=_cmd_tick)

    p_demo = sub.add_parser("demo", help="Run deterministic offline end-to-end CarbeTech Factory demonstration")
    p_demo.add_argument("--config", default="config")
    p_demo.set_defaults(func=_cmd_demo)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
