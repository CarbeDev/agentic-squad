"""Organization-wide Orca artifact renderer for CarbeTech Factory.

Reconstructs the complete set of Orca bots (leadership + shared dynamic worker
pool), GitHub labels, and role-level Orca automations from declarative `config/`
and `squad/` templates — without duplicating a squad per repository.

Preserves upstream `squad/render.py` unchanged for single-repository compatibility.
"""
from __future__ import annotations

from pathlib import Path
import re
import shutil
from typing import Any

import yaml

from factory.config import FactoryConfig
from factory.organization import EXECUTION_WORKER_ROLES, Organization

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")

ORG_LABELS = [
    {"name": "support", "color": "d73a4a", "description": "User feedback / support report"},
    {"name": "support:triaged", "color": "f9d0c4", "description": "Triaged by discovery"},
    {"name": "type:docs", "color": "0075ca", "description": "Documentation / low-risk fast-track"},
    {"name": "type:bug", "color": "d73a4a", "description": "Bug fix requiring regression test"},
    {"name": "type:feature", "color": "a2eeef", "description": "Product feature"},
    {"name": "type:security", "color": "b60205", "description": "Security / critical workflow"},
    {"name": "type:incident", "color": "e11d21", "description": "Production incident"},
    {"name": "risk:low", "color": "0e8a16", "description": "Low risk"},
    {"name": "risk:medium", "color": "fbca04", "description": "Medium risk"},
    {"name": "risk:high", "color": "d93f0b", "description": "High risk"},
    {"name": "risk:critical", "color": "b60205", "description": "Critical risk (Founder approval required)"},
    {"name": "factory:intake", "color": "c5def5", "description": "Pending Sofia refinement"},
    {"name": "factory:arch-review", "color": "5319e7", "description": "Pending Alexandra architecture review"},
    {"name": "factory:reproducing", "color": "c5def5", "description": "Reproducing defect"},
    {"name": "factory:ready-for-spec", "color": "bfd4f2", "description": "Specification to author"},
    {"name": "factory:spec-review", "color": "bfd4f2", "description": "Specification under fresh-context review"},
    {"name": "factory:spec-changes", "color": "fbca04", "description": "Specification revisions needed"},
    {"name": "factory:ready-for-tests", "color": "0e8a16", "description": "Acceptance/regression tests to author"},
    {"name": "factory:ready-for-dev", "color": "0e8a16", "description": "Implementation (tests frozen)"},
    {"name": "factory:in-review", "color": "1d76db", "description": "Code review in progress"},
    {"name": "factory:security-review", "color": "b60205", "description": "Security review in progress"},
    {"name": "factory:preview-check", "color": "5319e7", "description": "Preview validation in progress"},
    {"name": "factory:ci-check", "color": "1d76db", "description": "Programmatic CI and policy gate"},
    {"name": "factory:ready-to-merge", "color": "006b75", "description": "Authorized for merge"},
    {"name": "factory:ready-to-release", "color": "006b75", "description": "Ready for release"},
    {"name": "factory:released", "color": "0e8a16", "description": "Shipped"},
    {"name": "factory:needs-human", "color": "b60205", "description": "Awaiting verified human decision"},
    {"name": "factory:blocked", "color": "d93f0b", "description": "Blocked pending intervention"},
    {"name": "factory:failed", "color": "b60205", "description": "Execution failed after bounded retries"},
    {"name": "factory:in-progress", "color": "ededed", "description": "Active execution lease"},
]


def _fill(text: str, values: dict[str, Any]) -> str:
    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        return str(values.get(key, m.group(0)))

    return PLACEHOLDER_RE.sub(repl, text)


def render_organization(config: FactoryConfig, *, repo_root: Path, out_dir: Path) -> dict[str, Any]:
    """Render shared leadership + dynamic worker bots, labels, and automations into `out_dir`."""
    org = Organization(config)
    out = Path(out_dir)
    if (out / "bots").exists():
        shutil.rmtree(out / "bots")
    (out / "bots").mkdir(parents=True, exist_ok=True)

    project_list = ", ".join(f"{p.name} (`{p.repo}`)" for p in sorted(config.projects.values(), key=lambda x: x.id))
    common_vars = {
        "org_name": org.name,
        "founder": org.founder.name,
        "owner": org.founder.name,
        "product": org.name,
        "repo": "multi-project (see config/projects/)",
        "project_list": project_list,
        "language": config.organization.get("default_language", "English"),
        "timezone": config.organization.get("timezone", "Europe/Paris"),
        "support_label": "support",
        "specs": "specs/",
        "tests": "tests/",
        "protected": "`.github/`, `.factory/`, `config/policies.yaml`, `factory/policy.py`, `factory/guard.py`",
        "release_branch": "main",
        "merge": "rebase",
        "deploy": "Configured per project in config/projects/<id>.yaml (auto production deploy disabled by default).",
        "release_url": "project release URL",
        "test_framework": "project test framework",
        "cmd_install": "project validation_commands.install",
        "cmd_check": "project validation_commands.check",
        "cmd_test": "project validation_commands.test",
        "cmd_build": "project validation_commands.build",
        "cmd_all": "project validation commands via Nix/bootstrap",
        "clone": "ephemeral isolated workspace",
        "squad_home": str(out),
        "kit": str(repo_root),
        "context": f"{org.name} autonomous multi-project software production organization managing: {project_list}.",
        "large_diff_lines": 400,
    }

    roles_cfg = config.agents.get("roles") or {}
    defaults_cfg = config.agents.get("defaults") or {}
    rendered_bots: list[str] = []

    # 1. Render leadership bots (Alexandra, Sofia, Thomas — NOT Kevin, who is the human Founder)
    for leader_id in ("alexandra", "sofia", "thomas"):
        leader = org.get_leader(leader_id)
        if not leader or not leader.soul_path:
            continue
        soul_src = repo_root / leader.soul_path
        role_cfg = {**defaults_cfg, **(roles_cfg.get(leader_id) or {})}
        vars_for_role = {
            **common_vars,
            "agent": role_cfg.get("provider", "claude"),
            "model": role_cfg.get("model", "claude-sonnet-4-5"),
        }
        soul_text = _fill(soul_src.read_text(encoding="utf-8"), vars_for_role)
        bdir = out / "bots" / leader_id
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / "SOUL.md").write_text(soul_text, encoding="utf-8")
        (bdir / "bot.yaml").write_text(
            yaml.safe_dump(
                {
                    "name": leader_id,
                    "kind": "leadership",
                    "provider": role_cfg.get("provider"),
                    "model": role_cfg.get("model"),
                    "reasoning_effort": role_cfg.get("reasoning_effort", "medium"),
                    "fallback_providers": role_cfg.get("fallback_providers") or [],
                    "tool_permissions": role_cfg.get("tool_permissions") or [],
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        rendered_bots.append(leader_id)

    # 2. Render shared dynamic execution worker bots (reusing upstream squad/bots/ + carbetech workers)
    upstream_common = (repo_root / "squad" / "bots" / "COMMON.md").read_text(encoding="utf-8")
    for role in EXECUTION_WORKER_ROLES:
        role_cfg = {**defaults_cfg, **(roles_cfg.get(role) or {})}
        vars_for_role = {
            **common_vars,
            "agent": role_cfg.get("provider", "claude"),
            "model": role_cfg.get("model", "claude-sonnet-4-5"),
        }
        carbetech_soul = repo_root / "squad" / "carbetech" / "workers" / role / "SOUL.md"
        upstream_soul = repo_root / "squad" / "bots" / role / "SOUL.md"
        if carbetech_soul.is_file():
            soul_text = _fill(carbetech_soul.read_text(encoding="utf-8"), vars_for_role)
        elif upstream_soul.is_file():
            soul_text = (
                _fill(upstream_soul.read_text(encoding="utf-8"), vars_for_role).rstrip()
                + "\n\n"
                + _fill(upstream_common, vars_for_role)
            )
        else:
            continue

        bdir = out / "bots" / role
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / "SOUL.md").write_text(soul_text, encoding="utf-8")
        (bdir / "bot.yaml").write_text(
            yaml.safe_dump(
                {
                    "name": role,
                    "kind": "execution_worker",
                    "provider": role_cfg.get("provider"),
                    "model": role_cfg.get("model"),
                    "reasoning_effort": role_cfg.get("reasoning_effort", "medium"),
                    "timeout_seconds": role_cfg.get("timeout_seconds", 900),
                    "max_attempts": role_cfg.get("max_attempts", 3),
                    "max_cost_usd": role_cfg.get("max_cost_usd"),
                    "fallback_providers": role_cfg.get("fallback_providers") or [],
                    "tool_permissions": role_cfg.get("tool_permissions") or [],
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        rendered_bots.append(role)

    # 3. Write organization-wide labels & native Orca automations.
    # Orca automations drive every wakeup natively; each automation's `precheck`
    # invokes `carbetech-factory precheck --role <role>` (zero LLM cost) so
    # global/per-project concurrency, fairness, dependencies, budgets, pauses,
    # emergency stop, and stale-lease recovery are enforced deterministically
    # BEFORE an Orca bot ever wakes up.
    (out / "labels.yaml").write_text(
        yaml.safe_dump({"labels": ORG_LABELS}, sort_keys=False),
        encoding="utf-8",
    )

    worker_schedules = {
        "discovery": ("*/5 * * * *", "Reproduce bugs & triage opportunities"),
        "spec": ("*/3 * * * *", "Author or update specifications"),
        "spec-review": ("*/3 * * * *", "Review specifications in fresh context"),
        "tests": ("*/3 * * * *", "Author failing acceptance/regression tests"),
        "dev": ("*/2 * * * *", "Implement code in isolated project workspace"),
        "review": ("*/3 * * * *", "Independent code review"),
        "security-review": ("*/3 * * * *", "Independent security review"),
        "visual-review": ("*/5 * * * *", "Preview environment validation"),
        "gatekeeper": ("*/2 * * * *", "Programmatic CI & policy gate evaluation"),
        "release": ("*/3 * * * *", "Merge, version, release, and controlled deploy"),
        "ops": ("*/2 * * * *", "Incident investigation & authorized mitigation"),
    }

    automation_entries: list[dict[str, Any]] = [
        # Leadership scheduled automations (invoked on demand / schedule, not always-on daemons)
        {
            "bot": "alexandra",
            "name": "Daily Engineering Report",
            "trigger": (config.notifications.get("agora") or {}).get("daily_report_cron", "0 18 * * 1-5"),
            "provider": (roles_cfg.get("alexandra") or {}).get("provider", "claude"),
            "model": (roles_cfg.get("alexandra") or {}).get("model", "claude-opus-4-5"),
            "precheck": "true",
            "prompt": (
                "Run `carbetech-factory report --config config --notify` and summarize completed work, "
                "WIP, blockers, quality concerns, costs, and decisions requiring Kevin."
            ),
        },
        {
            "bot": "alexandra",
            "name": "Architecture Review & Severity Triage",
            "trigger": "*/3 * * * *",
            "provider": (roles_cfg.get("alexandra") or {}).get("provider", "claude"),
            "model": (roles_cfg.get("alexandra") or {}).get("model", "claude-opus-4-5"),
            "precheck": "carbetech-factory precheck --config config --role alexandra",
            "prompt": (
                "Claim the next assigned leadership task with `carbetech-factory claim --config config "
                "--role alexandra --worker-id orca-alexandra`, complete the stage per your SOUL.md, "
                "then finalize through the unified pipeline with `carbetech-factory finalize --config config --execution-id <id>`."
            ),
        },
        {
            "bot": "sofia",
            "name": "Portfolio Backlog Refinement",
            "trigger": "*/5 * * * *",
            "provider": (roles_cfg.get("sofia") or {}).get("provider", "claude"),
            "model": (roles_cfg.get("sofia") or {}).get("model", "claude-sonnet-4-5"),
            "precheck": "carbetech-factory precheck --config config --role sofia",
            "prompt": (
                "Claim the next refinement task with `carbetech-factory claim --config config "
                "--role sofia --worker-id orca-sofia`, refine acceptance criteria per your SOUL.md, "
                "and finalize through the unified pipeline with `carbetech-factory finalize --config config --execution-id <id>`."
            ),
        },
        {
            "bot": "thomas",
            "name": "Quality & Flaky Failure Audit",
            "trigger": "0 10 * * 1-5",
            "provider": (roles_cfg.get("thomas") or {}).get("provider", "codex"),
            "model": (roles_cfg.get("thomas") or {}).get("model", "gpt-5-codex"),
            "precheck": "carbetech-factory status --config config --json | grep -q '\"blocked_tasks\"'",
            "prompt": (
                "Audit recurring failures, acceptance test integrity, and release readiness across "
                "active CarbeTech projects per your SOUL.md."
            ),
        },
    ]

    # Shared dynamic execution worker automations (one automation per role across ALL projects)
    for role in EXECUTION_WORKER_ROLES:
        role_cfg = {**defaults_cfg, **(roles_cfg.get(role) or {})}
        cron, title = worker_schedules.get(role, ("*/3 * * * *", f"Run {role} stage"))
        verdict_hint = (
            " Emit an explicit structured verdict (`--verdict approved|changes_requested|inconclusive` "
            "or `FACTORY_VERDICT: ...`); anything ambiguous is treated as `inconclusive` and blocks progression."
            if role in ("review", "spec-review", "security-review", "visual-review")
            else ""
        )
        automation_entries.append(
            {
                "bot": role,
                "name": title,
                "trigger": cron,
                "provider": role_cfg.get("provider", "claude"),
                "model": role_cfg.get("model", "claude-sonnet-4-5"),
                "precheck": f"carbetech-factory precheck --config config --role {role}",
                "prompt": (
                    f"Eligible work is ready for role `{role}`. First run "
                    f"`carbetech-factory claim --config config --role {role} --worker-id orca-{role}` "
                    f"to acquire an atomic lease and target project/issue JSON. Execute the stage in an "
                    f"isolated workspace following your SOUL.md, renew long runs via `carbetech-factory heartbeat`, "
                    f"and finish by calling `carbetech-factory finalize --config config --execution-id <id>` "
                    f"(runs guard, push, PR update, SHA attestation, policy, label transition, and lease release)."
                    f"{verdict_hint}"
                ),
            }
        )

    automations = {
        "defaults": {
            "runs_in": "new",
            "timezone": config.organization.get("timezone", "Europe/Paris"),
        },
        "automations": automation_entries,
    }
    (out / "automations.yaml").write_text(
        yaml.safe_dump(automations, sort_keys=False, width=200),
        encoding="utf-8",
    )

    manifest = {
        "organization": org.name,
        "rendered_bots": sorted(rendered_bots),
        "project_count": len(config.projects),
        "projects": sorted(config.projects.keys()),
    }
    (out / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return manifest
