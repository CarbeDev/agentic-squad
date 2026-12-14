# CarbeTech Factory — Implementation Plan

## Baseline Discovery Summary

The upstream `agentic-squad` repository (MIT License, Copyright 2026 Yoan Bernabeu) provides:
- A clean, lightweight Python + Bash + YAML + GitHub CLI (`gh`) + Orca (`orca-ide`) kit.
- Ten single-repo Orca bots (`foreman`, `discovery`, `po`, `spec`, `spec-review`, `gatekeeper`, `tests`, `dev`, `review`, `release`) rendered via `squad/render.py` from `.factory/project.yaml` and `.factory/policy.yaml`.
- GitHub issues and labels (`factory:*`, `human:go`, `human:no-go`) as task state, with scheduled `orca-ide automations` prechecks.
- A deterministic CI lane guard (`templates/.github/workflows/factory-guard.yml`) enforcing `Factory-Role` commit boundaries (`spec`, `tests`, `dev`, `protected`).
- An Ubuntu server bootstrap script (`install/bootstrap.sh`), GitHub token helper (`install/gh-login.sh`), experimental `orca-board/` plugin, Astro `site/`, and `tests/test.sh` (61 shell/Python/git checks).

### Key Gaps to Evolve
1. Single-repo / duplicated-bot model (`bot_prefix`) instead of an organization-wide multi-project registry with dynamic worker allocation and fair scheduling.
2. Single fixed workflow pipeline instead of policy-selected declarative workflows (`fast-track`, `bug-fix`, `feature`, `critical`, `incident`).
3. Prompt-only governance (`policy.yaml`) and non-SHA-bound label approvals instead of programmatic policy enforcement outside the LLM with verified, artifact-bound approvals and untrusted-input isolation.
4. Naive `factory:in-progress` locking without atomic claims, leases, heartbeats, expiration, crash recovery, idempotency, or concurrency controls.
5. Single global provider/model instead of role-level provider/model/effort/fallback/quota-aware configuration.
6. No Nix flake, isolated ephemeral execution workspaces, or Foundry/Bedrock integration artifacts.
7. No structured execution telemetry, Burnary-ready cost/metrics export, Agora/Mattermost fault-tolerant notifications, deployment/preview hooks, event ingestion pipeline, or factory self-management safeguards.

## Architectural Decisions

- **Modular monolith in Python 3 (`factory/` package)**: Reuses Python 3 + PyYAML + Bash + `gh` + `orca-ide` without introducing a rewrite, distributed orchestrator, vector DB, or custom agent runtime.
- **GitHub remains authoritative product state**: A small SQLite state store (`factory/state.py`) handles only execution-plane durability (atomic leases, heartbeats, idempotency keys, retry/backoff state, quota cooldowns, emergency stop, execution records, event dedup ledger) — never a second product backlog.
- **Full upstream compatibility**: Existing `squad/render.py`, `squad/render.sh`, `squad/apply.sh`, `squad/update.sh`, `templates/`, `examples/la-douloureuse/`, and `tests/test.sh` remain functional and tested.
- **External enforcement**: Policy evaluation, lane/acceptance-test integrity, approval SHA verification, and self-management control-plane protection are enforced programmatically in `factory/policy.py`, `factory/guard.py`, and CI (`factory-guard.yml`), never left solely to prompts.

## Phased Execution Plan

### Phase 1 — Foundation
- Verify upstream baseline (`tests/test.sh`).
- Preserve upstream MIT license and attribution (`LICENSE`, `NOTICE` / attribution in docs).
- Add root `flake.nix` + `pyproject.toml` for reproducible Nix dev shell and packaging.
- Introduce CarbeTech Factory declarative configuration-as-code layout under `config/`:
  - `config/organization.yaml`
  - `config/workflows.yaml`
  - `config/policies.yaml`
  - `config/agents.yaml`
  - `config/projects/` (illustrative configs: `hailing.yaml`, `snapmare.yaml`, `pivoine.yaml`, `burnary.yaml`, `kasugai.yaml`, `sentinel.yaml`, `carbetech-factory.yaml`)
- Build `factory/config.py` with schema validation and full reconstruction verification.

### Phase 2 — Production Engine
- `factory/registry.py`: Multi-project registry, validation, pause/resume, self-managed project detection.
- `factory/state.py`: Durable SQLite store with atomic `BEGIN IMMEDIATE` claims, TTL leases, heartbeats, stale lease recovery, idempotency ledger, bounded retries + exponential backoff, emergency stop.
- `factory/scheduler.py`: Org-wide dynamic worker scheduler with global & per-project concurrency limits, priority + anti-starvation aging, fairness across projects, dependency resolution, budget gating, pause & emergency stop enforcement.
- `factory/workflows.py`: Declarative state machine for `fast-track`, `bug-fix`, `feature`, `critical`, `incident`; policy-driven selection; monotonic risk escalation (no agent downgrade); failure/retry/approval transitions.
- `factory/policy.py`: Programmatic governance engine (role RBAC, project overrides, workflow rules, protected paths, budgets, release gates, deny-by-default, verified SHA-bound approvals with automatic invalidation on artifact change, untrusted input isolation, factory self-modification guardrails).
- `factory/guard.py` + strengthened `templates/.github/workflows/factory-guard.yml`: Programmatic lane, acceptance-test, policy, and self-management commit verification.
- `factory/github_adapter.py`: `GitHubClient` interface (`GhCliGitHubClient` + deterministic `InMemoryGitHubClient`).
- `factory/runtime.py`: End-to-end execution loop with atomic claim, recovery, validation, policy enforcement, auto-merge for authorized low-risk tasks, and audit trails.

### Phase 3 — Execution Environment
- `factory/providers.py`: Role-level provider/model/effort/timeout/attempts/cost/fallback/tool-permission config; `OrcaCliBackend` + `MockProviderBackend`; quota-aware pause, retry, authorized fallback, and escalation without bypassing gates.
- `factory/environment.py`: Isolated ephemeral workspace lifecycle, `flake.nix` / `nix develop` execution wrapper, non-Nix bootstrap hooks, project validation command runner, minimal sanitized environment, secret redaction, guaranteed cleanup.
- `factory/deployment.py`: Configurable build, preview (`preview.json` support), test data, deploy, health check, and rollback hooks; isolated deploy credentials; explicit opt-in for auto production deploy; failure escalation/rollback handling.
- `install/foundry/`: Foundry systemd units, NixOS/Bedrock module example, updated `install/bootstrap.sh`.

### Phase 4 — Organization
- `factory/organization.py`: Leadership roles (Kevin/Founder, Alexandra/Engineering Manager, Sofia/Product Manager, Thomas/Quality Lead), delegated authority boundaries, dynamic execution worker pool roles (`discovery`, `spec`, `spec-review`, `tests`, `dev`, `review`, `security-review`, `visual-review`, `release`, `ops`, `architect`).
- Leadership & new worker `SOUL.md` definitions in `squad/leadership/` and `squad/bots/` plus org-aware renderer (`factory/render_org.py`) that integrates cleanly with Orca bots and automations while preserving `squad/render.py`.

### Phase 5 — Operations
- `factory/observability.py`: Structured execution records, actual vs. estimated vs. unknown token/cost tracking, org/project metrics aggregation, Burnary-compatible JSON/JSONL export, secret redaction.
- `factory/notifications.py`: Generic `NotificationAdapter`, Agora (`MattermostWebhookAdapter`), daily report builder, fault-isolated delivery (outages never interrupt execution).
- `factory/ingestion.py`: Modular `EventSource` contract, deduplication, severity classification, evidence attachment, project mapping, prioritization, escalation, plus demonstrable GitHub-native event source.
- `factory/cli.py`: Full CLI (`python3 -m factory`) including deterministic `demo` command.

### Phase 6 — Validation & Documentation
- Preserve and pass all 61 upstream `tests/test.sh` checks.
- Comprehensive `pytest` suite covering all 20 required acceptance scenarios plus edge cases.
- End-to-end deterministic demonstration (`examples/carbetech-demo/` + `python3 -m factory demo`).
- Complete documentation suite: `README.md`, `docs/architecture.md`, `docs/installation.md`, `docs/foundry-deployment.md`, `docs/project-onboarding.md`, `docs/workflows.md`, `docs/agents.md`, `docs/governance-and-security.md`, `docs/migration-from-agentic-squad.md`, `docs/end-to-end-demo.md`, and `docs/implementation-report.md`.
- Atomic git commits per phase (local only, never pushing to remote).
