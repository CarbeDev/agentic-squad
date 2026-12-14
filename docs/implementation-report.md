# CarbeTech Factory — Implementation Report

## 1. Implemented Features

### Multi-Project Organization & Dynamic Scheduling
- Declarative multi-project registry (`factory/registry.py`, `config/projects/*.yaml`) supporting project ID, GitHub repo, enabled workflows, priority, per-project concurrency limits, Nix/bootstrap environment settings, validation commands, role-level agent overrides, policy overrides, budget limits, deployment hooks, enabled/paused status, and factory self-management flag.
- Illustrative portfolio configurations included for **Hailing**, **Snapmare**, **Pivoine**, **Burnary**, **Kasugai**, **Sentinel**, and **CarbeTech Factory** (no invented URLs, credentials, or live deployment endpoints).
- Organization-wide dynamic scheduler (`factory/scheduler.py`) allocating a shared execution worker pool across projects with:
  - Global and per-project concurrency limits enforced atomically inside SQLite `BEGIN IMMEDIATE` transactions.
  - Priority scoring combined with anti-starvation wait-time aging and fairness penalties across active projects.
  - Intra-project (`#<n>`) and cross-project (`<project>#<n>`) dependency awareness.
  - Budget cap gating, project pause/resume, and global emergency stop.

### Organizational Leadership & Execution Workers
- Persistent leadership identities & delegated authority model (`factory/organization.py`, `config/organization.yaml`):
  - **Kevin (Founder):** strategy, financial commitments, high-risk approvals, governance & control-plane changes.
  - **Alexandra (Engineering Manager):** architecture reviews, severity classification, engineering standards, daily engineering reporting (`squad/carbetech/leadership/alexandra/SOUL.md`).
  - **Sofia (Product Manager):** backlog refinement, acceptance criteria, routine product approvals capped at `medium` risk (`squad/carbetech/leadership/sofia/SOUL.md`).
  - **Thomas (Quality Lead):** testing strategy, acceptance test integrity, release readiness, strictly independent from `dev`, cannot bypass security policies (`squad/carbetech/leadership/thomas/SOUL.md`).
- Shared on-demand worker pool reusing upstream `squad/bots/` roles plus specialized CarbeTech workers (`security-review`, `visual-review`, `ops`) rendered via `factory/render_org.py`.

### Configurable Declarative Workflows
- Five policy-selected declarative workflows (`config/workflows.yaml`, `factory/workflows.py`):
  - `fast-track`: `development → review → ci → merge`
  - `bug-fix`: `reproduction → regression_tests → development → review → ci → merge`
  - `feature`: `refinement → specification → specification_review → acceptance_tests → development → code_review → ci → merge`
  - `critical`: `refinement → architecture_review → specification → specification_review → acceptance_tests → development → code_review → security_review → preview_validation → human_approval → release`
  - `incident`: `investigation → severity_classification → mitigation → regression_tests → fix → review → controlled_deployment → postmortem` (mitigations restricted to explicit allowlist).
- Monotonic risk escalation: agents may escalate risk upward, never downgrade (`RiskDowngradeError`).

### Programmatic Governance, Security & Self-Management
- External deny-by-default policy engine (`factory/policy.py`, `config/policies.yaml`):
  - Role-based allowlist permissions.
  - Mandatory Founder approval for payments, auth/authz, production secrets, destructive data operations, financial commitments, security policy modifications, critical operations, and factory control-plane changes.
  - Cryptographic HMAC-SHA256 `ApprovalAttestation` bound to verified identity and exact PR `head_sha` — any post-approval artifact/HEAD change invalidates the approval (`approval_invalidated_artifact_changed`).
  - Rejects untrusted approval sources (`github_comment`, `github_label`, `issue_body`, `commit_author`, `llm_text`).
  - Wraps untrusted issue/comment/event content in `<untrusted_data authorization="NEVER">` envelopes with prompt-injection pattern detection.
- Programmatic commit-lane, acceptance-test, and policy guard (`factory/guard.py` + `templates/.github/workflows/carbetech-policy-guard.yml` + preserved `templates/.github/workflows/factory-guard.yml`).
- Factory self-management protections (`config/projects/carbetech-factory.yaml`): `auto_merge.enabled: false`, `auto_production_deploy: false` enforced in schema and policy, control-plane changes require independent review and verified Founder approval.

### Provider-Agnostic Orca Execution & Quota Recovery
- Role-level provider/model/effort/timeout/attempt/cost/fallback/tool-permission configuration (`config/agents.yaml`, `factory/providers.py`) supporting `claude`, `codex`, `gemini`, and `deepseek`-compatible providers via Orca (`OrcaCliBackend`) plus deterministic `MockProviderBackend`.
- Quota-aware cooldown tracking, authorized fallback provider selection, and clean escalation when all providers are exhausted without ever bypassing quality gates or approvals.

### Reproducible Environments, Foundry Integration & Deployments
- Root `flake.nix` + pinned `flake.lock` + `pyproject.toml` delivering reproducible `devShell` and `carbetech-factory` flake package.
- `WorkspaceManager` (`factory/environment.py`): isolated ephemeral workspaces, ambient secret stripping, `nix develop --ignore-environment` wrapping when `flake.nix` is present, non-Nix bootstrap hooks, project validation execution, secret redaction (`redact_secrets`), and guaranteed cleanup.
- `DeploymentManager` (`factory/deployment.py`): build, preview (`preview.json`), test data, production deploy, health check, and rollback hooks; isolated deploy credentials; explicit opt-in for automatic production deployment; configurable `escalate` / `rollback` / `rollback_and_escalate` failure policies.
- Foundry / Bedrock integration artifacts (`install/foundry/foundry-module.nix`, systemd service & timer units, optional `INSTALL_NIX=1` in `install/bootstrap.sh`).

### Reliability, Observability, Notifications & Continuous Operations
- Durable SQLite execution-state store (`factory/state.py`): atomic `BEGIN IMMEDIATE` claims, TTL leases, heartbeats, stale/abandoned lease recovery, idempotency keys preventing duplicate side effects after crashes, bounded retries with exponential backoff, blocked/failed/escalated states.
- Structured execution records & metrics (`factory/observability.py`): tracks actual vs. estimated vs. unknown token usage and cost (unknown costs explicitly remain `null` / `unknown`), computes org & project metrics, exports Burnary-compatible JSONL without depending on Burnary at runtime.
- Fault-isolated notification dispatcher (`factory/notifications.py`): optional Agora (`MattermostWebhookAdapter`) + Alexandra's daily engineering report; Mattermost outages never interrupt execution.
- Modular event ingestion (`factory/ingestion.py`): generic `EventSource` / `NormalizedEvent` contract + demonstrable `GitHubNativeEventSource` with SHA-256 deduplication, severity classification, evidence attachment, and critical escalation.
- Unified CLI (`factory/cli.py`, `python3 -m factory`) including deterministic offline `demo`.

---

## 2. Architectural Decisions

1. **Modular monolith in Python 3 (`factory/`)**: Evolved the existing Python + Bash + YAML + `gh` + Orca stack rather than rewriting into another language or adding distributed orchestration infrastructure.
2. **GitHub authoritative state + lightweight SQLite execution plane**: Product backlogs, issues, PRs, and releases remain on GitHub. SQLite (`factory/state.py`) stores only execution-plane primitives (atomic leases, idempotency ledger, retries, quota cooldowns, approval attestations, telemetry, event dedup).
3. **Upstream compatibility via namespace separation**: Kept all 10 upstream bots untouched under `squad/bots/` so `squad/render.py` and `tests/test.sh` remain 100% compatible, while placing CarbeTech leadership and specialized worker SOULs under `squad/carbetech/` and rendering the organization via `factory/render_org.py`.
4. **Externalized governance**: Moved all critical policy, approval SHA binding, lane, acceptance-test, and self-management checks into deterministic Python code (`factory/policy.py`, `factory/guard.py`) and CI workflows rather than relying on LLM prompts.

---

## 3. Upstream Components Preserved vs. Modified

### Preserved Unchanged
- `LICENSE` (MIT License, Copyright 2026 Yoan Bernabeu)
- `squad/render.py`, `squad/render.sh`, `squad/apply.sh`, `squad/update.sh`, `squad/FLOW.md`, `squad/automations.yaml`, `squad/labels.yaml`
- All 10 upstream bots in `squad/bots/` and `squad/bots/COMMON.md`
- `templates/.factory/project.yaml`, `templates/.factory/policy.yaml`, `templates/.github/workflows/factory-guard.yml`, `templates/.github/ISSUE_TEMPLATE/`
- `examples/la-douloureuse/`
- `orca-board/` and `site/`
- `tests/test.sh` (all 61 checks)

### Modified
- `.gitignore`: added `.factory-state/`, `__pycache__/`, `.pytest_cache/`, `*.pyc`, `*.egg-info/`
- `.github/workflows/ci.yml`: added `python3-pytest` and `pytest -v` step alongside `bash tests/test.sh`
- `install/bootstrap.sh`: added optional `INSTALL_NIX=1` multi-user Nix setup (default `0`, preserving upstream behavior)
- `README.md`: updated for CarbeTech Factory with upstream attribution and links to full documentation

---

## 4. Tests Executed and Actual Results

All tests were executed locally inside the reproducible Nix devShell (`nix --extra-experimental-features "nix-command flakes" develop`). **No live GitHub, Orca server, Mattermost, or production deployment integration tests were executed** — all tests used deterministic local fixtures, in-memory GitHub state, temporary git repositories, and mock provider backends.

| Test Suite / Command | Result | Details |
|---|---|---|
| `bash tests/test.sh` (upstream kit) | **PASSED** (61/61 checks) | Shell syntax, example & template rendering, `bot_prefix`, `large_diff_lines`, `update.sh`, and 18 `factory-guard` git lane checks |
| `pytest -v` (`tests/test_carbetech_factory.py` + `tests/test_environment_and_ops.py`) | **PASSED** (28/28 tests in 13.02s) | Covers all 20 required acceptance scenarios (Fast Track, Bug Fix, Critical approval gate, concurrent claim race, multi-project concurrency, per-project concurrency cap, crash recovery without duplicate side effects, provider quota fallback & exhaustion escalation, rejected acceptance-test tampering, rejected policy tampering, approval invalidation on artifact change, CI failure blocking merge, paused project blocking, emergency stop, Agora notification failure isolation, deployment rollback/escalation policy, untrusted issue prompt injection & forged approvals, config-as-code reconstruction, upstream `test.sh`, and fresh-install `demo`) + 8 unit/integration tests (starvation aging, cross-project deps, Nix/non-Nix isolation & cleanup, secret redaction, `preview.json`, Burnary JSONL export, leadership authority bounds, event ingestion dedup) |
| `nix run . -- validate --config config` | **PASSED** | Built flake derivation and validated all 7 projects, 5 workflows, and deny-by-default policies |
| `nix run . -- render --config config --out /tmp/...` | **PASSED** | Rendered 14 shared org bots (`alexandra`, `sofia`, `thomas` + 11 dynamic workers), `labels.yaml`, `automations.yaml`, zero leftover placeholders |
| `python3 -m factory demo --config config` | **PASSED** | Completed multi-project Fast Track (Hailing), Bug Fix (Burnary), Critical w/ Founder SHA-bound approval (Sentinel), deduplicated Dependabot ingestion (Pivoine), exported 30 Burnary JSONL records, generated Alexandra's daily report |
| `bash -n install/*.sh squad/*.sh tests/*.sh` | **PASSED** | All shell scripts syntax-valid |

---

## 5. Known Limitations

1. **Orca CLI live execution & usage telemetry**: `OrcaCliBackend` wraps `orca-ide worker run` with documented flags; exact token/cost stdout parsing depends on the installed Orca version and provider CLI. When usage is not emitted in structured form, it is explicitly recorded as `unknown` (`cost.usd: null`).
2. **Live GitHub/Orca/Foundry end-to-end execution**: Not executed against live repositories, live LLM APIs, or Foundry during this build (by design, as no credentials or infrastructure provisioning were authorized).
3. **DeepSeek-compatible providers**: Supported in configuration (`config/agents.yaml`) via an OpenAI-compatible Orca/CLI bridge; requires operator bridge setup on Foundry if used in production.
4. **Single-host SQLite concurrency**: SQLite WAL + `BEGIN IMMEDIATE` is ideal for Foundry's single-host modular monolith model; it is not designed for multi-node active-active distributed schedulers.

---

## 6. Security Considerations

- **Approval HMAC key management**: `FactoryRuntime` accepts `approval_secret` (defaulting to a local placeholder for offline demos/tests). In production on Foundry, operators MUST inject a high-entropy secret via Bedrock's `sops-nix`/`agenix` environment file and restrict file permissions to `0600`.
- **GitHub branch protection**: Programmatic CI enforcement (`factory-guard.yml`, `carbetech-policy-guard.yml`) must be paired with GitHub branch protection rules on target repos so agents cannot merge with red checks or bypass required status checks.
- **Least-privilege tokens**: Fine-grained GitHub tokens should be scoped to registered repos only; deployment credentials must be kept separate from development worker environments.
- **OS-level sandboxing**: `WorkspaceManager` provides ephemeral directories, stripped environment variables, and `nix develop --ignore-environment`. On Foundry, combine this with systemd hardening (`NoNewPrivileges`, `ProtectSystem=strict`, `PrivateTmp`) provided in `install/foundry/`.

---

## 7. External Dependencies

- **Runtime (Core):** Python 3.11+, `PyYAML` (bundled reproducibly in `flake.nix` / `flake.lock`), `git`, `bash`, `jq`, `yq` (v4 for `factory-guard.yml`).
- **Live Execution (Foundry):** Nix (flakes), `gh` CLI, Orca (`orca-ide`), Tailscale, and configured provider CLIs/accounts (`claude`, `codex`, `gemini`, or OpenAI-compatible bridge).
- **Optional Integrations:** Agora (Mattermost incoming webhook via `AGORA_WEBHOOK_URL`), Burnary (consumes exported JSONL offline — NOT a runtime dependency).

---

## 8. Remaining Manual Configuration (Operator Steps)

1. Replace illustrative placeholder repository names and validation/deployment commands in `config/projects/*.yaml` with real CarbeTech repositories.
2. Set `CARBETECH_FOUNDER_GITHUB`, production approval signing secret, and optional `AGORA_WEBHOOK_URL` in Foundry's Bedrock-managed secrets file (`/etc/carbetech-factory/runtime.env` or sops-nix).
3. Authenticate `gh` (`install/gh-login.sh`) and provider accounts in Orca on Foundry.
4. Import `install/foundry/foundry-module.nix` in Bedrock (or install systemd units on Ubuntu) and enable branch protection with `factory-guard` / `carbetech-policy-guard` on registered GitHub repositories.

---

## 9. Deferred Functionality

- Live SaaS adapters for PostHog, Sentry/error-monitoring platforms, and custom feedback webhooks (generic `EventSource` / `NormalizedEvent` contract and GitHub-native source are implemented and tested; external adapters can be added without modifying the ingestion pipeline).
- Custom web UI / graphical dashboard (explicitly out of scope for this iteration; machine-readable JSON/JSONL metrics and CLI `status`/`report` are provided instead).
- Automated multi-provider live billing reconciliation (explicitly deferred to Burnary consuming `burnary-events.jsonl`).
