# Project Onboarding Guide

Adding a new product to CarbeTech Factory requires **no duplicated bot fleet** — you declare a single YAML file under `config/projects/` and add CI guard workflows to the target repository.

## 1. Create `config/projects/<project-id>.yaml`

```yaml
id: my-product
name: My Product
repo: carbetech/my-product
enabled: true
paused: false
priority: 75                  # 1..100 (fairness aging prevents starvation of lower priorities)
max_concurrency: 2            # Max simultaneous workers for this project
default_branch: main
language: English
support_label: support

enabled_workflows:
  - fast-track
  - bug-fix
  - feature
  - critical
  - incident

environment:
  use_nix: true               # Automatically runs inside `nix develop` if flake.nix exists
  bootstrap_command: ""       # Used when use_nix is false or flake.nix is absent
  env_passthrough: [CI]

paths:
  specs: specs/
  tests: tests/
  protected:
    - .github/
    - .factory/

validation_commands:
  install: "pnpm install --frozen-lockfile"
  check: "pnpm check"
  test: "pnpm test"
  build: "pnpm build"

agent_overrides:              # Optional per-role provider/model overrides
  dev:
    provider: claude
    model: claude-sonnet-4-5

policy_overrides:
  auto_merge:
    enabled: true
    max_diff_lines: 300

budgets:
  daily_usd: 35.0
  task_max_usd: 8.0

deployment:
  auto_production_deploy: false   # Must be explicitly opted in
  preview_config_file: preview.json
  commands:
    build: ""
    preview_create: ""
    preview_teardown: ""
    test_data: ""
    deploy: ""
    health_check: ""
    rollback: ""
  on_failure: rollback_and_escalate
```

## 2. Add CI Guardrails to the Target Repository

Copy into the target repository:
- `templates/.github/workflows/factory-guard.yml` (enforces `Factory-Role` commit lanes)
- Optional: `templates/.github/workflows/carbetech-policy-guard.yml`
- Optional: `preview.json` (see `examples/carbetech-demo/preview.json`)
- Optional: `flake.nix` so workers automatically execute inside the project's reproducible Nix devShell

## 3. Validate & Sync

```bash
python3 -m factory validate --config config
python3 -m factory render --config config --out .rendered/carbetech-factory
```

Configure GitHub branch protection on the target repo's default branch requiring `factory-guard` and project CI checks to pass before merge.
