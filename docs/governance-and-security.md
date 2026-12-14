# Governance & Security

CarbeTech Factory enforces critical governance and security rules **programmatically outside the LLM execution environment** via [factory/policy.py](../factory/policy.py), [factory/guard.py](../factory/guard.py), `factory-guard.yml`, and `carbetech-policy-guard.yml`.

## Deny-by-Default Governance

- `config/policies.yaml` enforces `default_decision: deny`.
- Every role (`founder`, `alexandra`, `sofia`, `thomas`, and all execution workers) has an explicit action allowlist. Any unlisted role or action is denied.

## Mandatory Founder (Kevin) Approvals

No agent or leadership role (including Alexandra, Sofia, or Thomas) can waive Founder approval for:
- Payment or billing infrastructure (`payments`, `**/billing/**`, `**/payments/**`, `**/stripe/**`)
- Authentication or authorization boundaries (`auth`, `authorization`, `**/auth/**`)
- Production secrets (`production_secrets`, `**/secrets/**`)
- Destructive data operations (`destructive_data`, destructive migrations)
- Financial commitments & budget cap increases
- Changes to organizational security policies (`config/policies.yaml`, `.factory/policy.yaml`, `.github/workflows/**`)
- Explicitly classified `critical` operations
- CarbeTech Factory control-plane self-modifications (`factory/`, `config/organization.yaml`, `config/policies.yaml`, `config/workflows.yaml`, `config/agents.yaml`, `install/`, `flake.nix`)

## Artifact-Bound Verified Approvals & Stage Attestations

- Approvals are represented as cryptographic HMAC-SHA256 `ApprovalAttestation` records bound to `(project_id, issue_number, pr_number, artifact_sha, approver_id, approver_role, scope, granted_at, expires_at)`.
- Code review (`code_review`), security review (`security_review`), and preview validation (`preview_validation`) are likewise recorded as signed SHA-bound `stage_attestations` — never hardcoded `True` at merge time.
- **Fail-Closed Secret Enforcement:** Production CLI commands (`precheck`, `claim`, `tick`) require `CARBETECH_APPROVAL_SECRET` (minimum 32 characters) and refuse to start if unset or weak.
- **Automatic Invalidation:** If any commit is pushed to the PR after approval or review (changing `head_sha`), both `PolicyEngine.verify_approval()` and `StateStore.has_valid_stage_attestation()` immediately reject the prior attestation.
- **Untrusted Sources Rejected:** Approvals claiming source `github_comment`, `github_label`, `issue_body`, `commit_author`, or `llm_text` are unconditionally rejected.

## Acceptance Test & Lane Integrity

- Acceptance and regression tests are authored by the `tests` role before implementation (`dev`).
- `factory/guard.py` and `templates/.github/workflows/factory-guard.yml` reject any `dev` commit (or roleless commit on `factory/*`) that modifies `paths.tests`, `paths.specs`, or `paths.protected`.
- Thomas (Quality Lead) remains strictly independent from `dev` implementation and cannot bypass security policies.

## Isolation & Secret Hygiene

- Git worktrees alone are NOT treated as a security isolation boundary.
- `WorkspaceManager` runs workers in ephemeral isolated directories with sanitized minimal environment variables (stripping `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `*_KEY`, `*_WEBHOOK`), controlled `PATH`, Nix `develop --ignore-environment` when `flake.nix` is present, and guaranteed teardown.
- `redact_secrets()` scrubs GitHub tokens, API keys, Tailscale keys, webhooks, and secret assignments from logs and telemetry records.
- Deployment credentials are supplied exclusively to `DeploymentManager` and never exposed to `dev` workers.
- All GitHub issue bodies, comments, and external ingested events are wrapped in `<untrusted_data authorization="NEVER">` envelopes and scanned for prompt-injection/privilege-escalation patterns.

## Factory Self-Management Protections

The factory manages its own repository via `config/projects/carbetech-factory.yaml` with hard guardrails:
- `auto_merge.enabled: false`
- `auto_production_deploy: false` (enforced by `config.py` and `policy.py` — cannot be enabled for self-managed factory)
- Control-plane changes require independent review AND verified Founder approval bound to `HEAD`.
- Running production factory (`/srv/carbetech-factory`) is physically separated from development workspaces.
