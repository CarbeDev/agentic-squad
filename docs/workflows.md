# Workflow Configuration Reference

Workflows are declared in [config/workflows.yaml](../config/workflows.yaml) and evaluated by [factory/workflows.py](../factory/workflows.py).

## Supported Workflows

| Workflow | Pipeline Stages | Auto-Merge Eligible | Acceptance Test Separation |
|---|---|---|---|
| `fast-track` | `development → review → ci → merge` | Yes (`risk=low`, CI & guard green, no protected paths) | No (low-risk docs/typos/minor fixes) |
| `bug-fix` | `reproduction → regression_tests → development → review → ci → merge` | Yes only when `risk=low` and policy allows | Yes (`tests` writes failing regression test before `dev`) |
| `feature` | `refinement → specification → specification_review → acceptance_tests → development → code_review → ci → merge` | No (requires Sofia/Founder approval) | Yes (`tests` writes acceptance tests before `dev`) |
| `critical` | `refinement → architecture_review → specification → specification_review → acceptance_tests → development → code_review → security_review → preview_validation → human_approval → release` | Never (mandatory Founder approval bound to HEAD SHA) | Yes + Security Review + Preview Validation |
| `incident` | `investigation → severity_classification → mitigation → regression_tests → fix → review → controlled_deployment → postmortem` | No | Yes + Restricted Mitigation Allowlist |

## Policy-Governed Selection

Workflow selection is deterministic and evaluated in priority order:
1. **Incident** (`type:incident`, `sev:1`, `sev:2`) → `incident`
2. **Critical** (`risk:critical`, `type:security`, sensitive domains like `payments`, `auth`, `authorization`, `secrets`, `destructive_migration`, `production_infra`, `security_policy`, `factory_control_plane`, or touching control-plane paths in `carbetech-factory`) → `critical`
3. **Bug Fix** (`type:bug`, `bug`, `regression`) → `bug-fix`
4. **Fast Track** (`type:docs`, `type:chore`, `fast-track`, `risk:low`, strictly capped at `max_risk: low`) → `fast-track`
5. **Default** → `feature`

## Monotonic Risk Escalation

- Any worker or leadership role may escalate risk upward (`low → medium → high → critical`).
- No worker or leadership role may unilaterally downgrade risk (`RiskDowngradeError`). Only the Founder (Kevin) can downgrade a risk classification.

## Authorized Incident Mitigations

Automated mitigations in the `incident` workflow are strictly restricted to the allowlist in `workflows.incident.authorized_mitigations`:
- `restart_service`
- `rollback_last_release`
- `enable_feature_flag_killswitch`
- `rate_limit_endpoint`

Any operation outside this list requires explicit human approval.
