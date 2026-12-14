# CarbeTech Factory

**Autonomous, multi-project software production organization built on GitHub, Orca, Nix, and programmatic governance.**

CarbeTech Factory evolves [agentic-squad](https://github.com/yoanbernabeu/agentic-squad) (MIT License, Copyright 2026 Yoan Bernabeu — preserved in [LICENSE](LICENSE) and [NOTICE](NOTICE)) from a single-repository squad into a portfolio-wide autonomous engineering organization capable of building, testing, reviewing, and operating multiple SaaS products with minimal human intervention.

---

## Core Principles

- **GitHub as state:** Issues, pull requests, labels, CI checks, and releases remain the authoritative source of truth for product work.
- **Orca as runtime:** Preserves Orca (`orca-ide`) as the underlying agent execution engine.
- **Nix as environment:** Reproducible execution environments via `flake.nix` and `nix develop`, plus configurable bootstrap commands for non-Nix projects.
- **Policies as governance:** Role permissions, protected paths, risk escalation, SHA-bound approvals, budgets, and merge gates are enforced programmatically outside the LLM.
- **Agents as workforce:** Dynamic, isolated execution workers allocated on demand across all registered projects rather than duplicated per repository.
- **Configuration as code:** The entire organization is reconstructible from version-controlled YAML under `config/`.
- **Autonomy by default:** Routine low-risk changes ship autonomously after CI, guardrails, and review pass; Founder (Kevin) involvement is reserved for strategy, high-risk operations, financial commitments, and factory control-plane changes.

---

## Organization Structure

| Role | Identity | Scope |
|---|---|---|
| **Founder** | Kevin | Company strategy, product vision, financial commitments, high-risk/critical approvals, governance & factory control-plane changes |
| **Engineering Manager** | Alexandra | Engineering coordination, architecture review, resource allocation, cross-project dependencies, incident triage, daily engineering reports |
| **Product Manager** | Sofia | Portfolio backlog, requirements discovery, refinement, acceptance criteria, prioritization, routine product approvals (up to `medium` risk) |
| **Quality Lead** | Thomas | Quality standards, test strategy, acceptance test integrity, regression prevention, release readiness (strictly independent from `dev`) |
| **Execution Workers** | Dynamic shared pool | `discovery`, `spec`, `spec-review`, `tests`, `dev`, `review`, `security-review`, `visual-review`, `gatekeeper`, `release`, `ops` |

Leadership roles represent persistent identities and delegated responsibilities invoked on demand or on schedule — not permanently running LLM processes.

---

## Declarative Workflows

Workflows are selected programmatically by policy according to issue type, risk, and sensitive domains (`config/workflows.yaml`). Agents may escalate risk monotonically, never downgrade it.

- **Fast Track** (`fast-track`): `Development → Review → CI → Merge` (low-risk docs, typos, minor UI/maintenance; auto-merge eligible when authorized by policy).
- **Bug Fix** (`bug-fix`): `Reproduction → Regression Tests → Development → Review → CI → Merge`.
- **Feature** (`feature`): `Refinement → Specification → Specification Review → Acceptance Tests → Development → Code Review → CI → Merge` (strict separation between test authorship and implementation).
- **Critical** (`critical`): `Refinement → Architecture Review → Specification → Specification Review → Acceptance Tests → Development → Code Review → Security Review → Preview Validation → Human Approval → Release`.
- **Incident** (`incident`): `Investigation → Severity Classification → Mitigation (authorized ops only) → Regression Tests → Fix → Review → Controlled Deployment → Postmortem`.

---

## Quick Start (Reproducible via Nix)

```bash
# 1. Enter the reproducible development shell
nix --extra-experimental-features "nix-command flakes" develop

# 2. Validate declarative organization & project configs
python3 -m factory validate --config config

# 3. Run the deterministic end-to-end multi-project demonstration (no credentials required)
python3 -m factory demo --config config

# 4. Run all automated tests (28 pytest tests + 61 upstream agentic-squad checks)
pytest -v
```

Without Nix (requires Python 3.11+, PyYAML, pytest, yq v4):

```bash
pip install -e ".[dev]"
python3 -m factory validate --config config
python3 -m factory demo --config config
bash tests/test.sh && pytest -v
```

---

## CLI Reference

| Command | Description |
|---|---|
| `python3 -m factory validate --config config` | Validate all organization, workflow, policy, agent, and project YAML configs |
| `python3 -m factory render --config config --out .rendered/org` | Render organization-wide Orca bots (`SOUL.md`, `bot.yaml`), `labels.yaml`, and `automations.yaml` |
| `python3 -m factory status --config config` | Show active/paused projects, emergency stop state, active leases, and org metrics |
| `python3 -m factory pause <project> --reason "..."` | Pause a project (prevents claiming new work immediately) |
| `python3 -m factory resume <project>` | Resume a paused project |
| `python3 -m factory stop --reason "..."` | Activate global emergency stop |
| `python3 -m factory unstop` | Clear global emergency stop |
| `python3 -m factory policy-check --base-ref <sha> --head-ref HEAD` | Programmatically verify commit lanes, acceptance-test integrity, and protected paths (CI-ready) |
| `python3 -m factory metrics --export-burnary out.jsonl` | Print org/project metrics and export Burnary-compatible JSONL |
| `python3 -m factory report [--notify]` | Generate Alexandra's daily engineering report (optionally post to Agora) |
| `python3 -m factory precheck --config config --role <role>` | Orca automation precheck: exits 0 only when fair, policy-eligible work exists for `<role>` (recovers expired leases) |
| `python3 -m factory claim --config config --role <role> --worker-id <id>` | Atomically claim the next fair eligible task for an Orca bot role and emit target project/issue JSON |
| `python3 -m factory heartbeat --execution-id <id>` | Renew an active worker lease TTL during long Orca runs |
| `python3 -m factory finalize --config config --execution-id <id>` | Unified stage finalization (guard, push, PR update, structured verdict, SHA attestation, atomic `--match-head-commit` merge, label transition, lease release) |
| `python3 -m factory release --execution-id <id>` | Delegates to `finalize` by default (`--force-lease-only` for emergency manual lease cleanup) |
| `python3 -m factory tick --config config` | Optional batch scheduling & execution cycle (alternative to native Orca automations) |
| `python3 -m factory demo --config config` | Run deterministic multi-project end-to-end demonstration |

---

## Repository Layout

```text
config/                  Declarative organization, workflows, policies, agents, and project registry
  organization.yaml      Leadership, runtime, scheduling, Agora, Burnary export, self-management rules
  workflows.yaml         Fast Track, Bug Fix, Feature, Critical, and Incident state machines
  policies.yaml          Deny-by-default RBAC, mandatory Founder approvals, budgets, auto-merge rules
  agents.yaml            Role-level providers (Claude, Codex, Gemini, DeepSeek), models, fallbacks
  projects/              Illustrative CarbeTech portfolio (hailing, snapmare, pivoine, burnary, kasugai, sentinel, carbetech-factory)
factory/                 Modular Python production engine (config, registry, state, scheduler, workflows,
                         policy, guard, providers, environment, deployment, organization, render_org,
                         observability, notifications, ingestion, runtime, cli)
squad/                   Preserved upstream 10-bot single-repo kit + CarbeTech leadership & specialized workers
templates/               Repo onboarding templates (.factory/, factory-guard.yml, carbetech-policy-guard.yml)
install/                 Server bootstrap + Foundry systemd units and Bedrock NixOS module example
examples/                Preserved upstream la-douloureuse demo + CarbeTech preview.json demo
tests/                   Upstream tests/test.sh (61 checks) + CarbeTech Factory pytest suite (28 tests)
docs/                    Complete architecture, operations, governance, deployment, and migration guides
```

---

## Documentation

- [Architecture](docs/architecture.md)
- [Installation Guide](docs/installation.md)
- [Foundry Deployment Guide (Bedrock / NixOS / systemd)](docs/foundry-deployment.md)
- [Project Onboarding Guide](docs/project-onboarding.md)
- [Workflow Configuration Reference](docs/workflows.md)
- [Agent & Provider Configuration Reference](docs/agents.md)
- [Governance & Security](docs/governance-and-security.md)
- [End-to-End Demonstration](docs/end-to-end-demo.md)
- [Migration from Upstream Agentic Squad](docs/migration-from-agentic-squad.md)
- [Implementation Plan](docs/implementation-plan.md) & [Implementation Report](docs/implementation-report.md)

## License & Attribution

Released under the [MIT License](LICENSE). Preserves upstream copyright and attribution to Yoan Bernabeu ([NOTICE](NOTICE)).
