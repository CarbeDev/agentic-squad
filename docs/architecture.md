# CarbeTech Factory — Architecture

## Design Philosophy

CarbeTech Factory is a **modular monolith** built in Python 3 + Bash + YAML on top of **GitHub**, **Orca**, and **Nix**. It intentionally avoids distributed orchestrators, vector databases, custom agent runtimes, mandatory MCP gateways, Kubernetes, or custom frontend dashboards.

```text
                    +-------------------------------------------+
                    |         GitHub (Authoritative State)      |
                    |  Issues · PRs · Reviews · CI · Releases   |
                    +---------------------+---------------------+
                                          |
                 +------------------------v------------------------+
                 |           CarbeTech Factory Control Plane       |
                 |  config/ (Org · Projects · Workflows · Policy)  |
                 |                                                 |
                 |  [Registry] -> [Scheduler (Fair/Deps/Limits)]   |
                 |                     |                           |
                 |  [SQLite Execution State: Leases/Idempotency]   |
                 |                     |                           |
                 |  [Workflow Engine] <-> [Policy Engine & Guard]  |
                 |                     |                           |
                 |  [Provider Router (Quota/Fallback)]             |
                 +------+------------------+------------------+----+
                        |                  |                  |
                        v                  v                  v
               +----------------+  +---------------+  +---------------+
               |  Orca Runtime  |  | Nix/Bootstrap |  | Observability |
               | (Claude/Codex/ |  |   Ephemeral   |  | Burnary JSONL |
               | Gemini/DeepSeek|  |  Workspaces   |  | Agora (Opt.)  |
               +----------------+  +---------------+  +---------------+
```

## Module Boundaries

| Module | Responsibility |
|---|---|
| `factory/config.py` | Declarative YAML loader, schema validation, env expansion, full config reconstruction |
| `factory/registry.py` | Multi-project registry, runtime pause/resume overlay, self-management identification |
| `factory/state.py` | Small durable SQLite execution-state store (atomic `BEGIN IMMEDIATE` claims, TTL leases, heartbeats, crash recovery, idempotency ledger, retry/backoff, quota cooldowns, verified approvals, execution telemetry, event dedup). Never duplicates GitHub's product backlog |
| `factory/scheduler.py` | Organization-wide dynamic worker selection & atomic claiming invoked natively by Orca automations (`precheck` / `claim`) or batch `tick`, enforcing global/per-project concurrency, priority + anti-starvation aging, cross-project dependencies, budget limits, pause, and emergency stop |
| `factory/workflows.py` | Declarative state machine for `fast-track`, `bug-fix`, `feature`, `critical`, and `incident`; policy-driven selection; monotonic risk escalation; authorized incident mitigation allowlist |
| `factory/policy.py` | External, deny-by-default governance engine: role RBAC, protected paths, mandatory Founder triggers, HMAC SHA-bound approval verification & invalidation on artifact change, untrusted-input isolation, self-management restrictions |
| `factory/guard.py` | Programmatic commit-lane, acceptance-test integrity, and policy-path verifier (also runnable in CI via `carbetech-policy-guard.yml`) |
| `factory/providers.py` | Role-level provider/model/effort/fallback resolution, `OrcaCliBackend`, `MockProviderBackend`, quota-aware cooldown + fallback + escalation |
| `factory/environment.py` | Ephemeral isolated workspaces, sanitized environment without ambient secrets, `flake.nix` / `nix develop` execution wrapper, non-Nix bootstrap, secret redaction, guaranteed cleanup |
| `factory/deployment.py` | Configurable preview (`preview.json`) and production deployment hooks with isolated deploy credentials, explicit auto-deploy opt-in, and rollback/escalation policies |
| `factory/organization.py` | Leadership roles (Kevin, Alexandra, Sofia, Thomas), delegated authority ceilings, dev-independence invariants, worker pool registry |
| `factory/render_org.py` | Reconstructs shared Orca bot `SOUL.md` / `bot.yaml`, org `labels.yaml`, and `automations.yaml` from `config/` + `squad/` |
| `factory/observability.py` | Execution records, actual vs. estimated vs. unknown cost accounting, org/project metrics, Burnary-compatible JSONL export |
| `factory/notifications.py` | Fault-isolated notification dispatcher with optional Agora (Mattermost) webhook adapter and Alexandra's daily engineering report |
| `factory/ingestion.py` | Modular event ingestion contract + demonstrable GitHub-native event source with deduplication and severity-based escalation |
| `factory/runtime.py` | Orchestrates recovery, stage execution, validation, guardrails, idempotent GitHub transitions, and telemetry |
| `factory/cli.py` | Unified CLI entry point (`carbetech-factory` / `python3 -m factory`) |

## Preserved Upstream Architecture

All upstream `agentic-squad` capabilities remain operational:
- `squad/render.py`, `squad/render.sh`, `squad/apply.sh`, `squad/update.sh`, and the 10 upstream bots under `squad/bots/`
- `templates/.github/workflows/factory-guard.yml`
- `examples/la-douloureuse/`
- `orca-board/` and `site/`
- `tests/test.sh` (all 61 upstream checks)
