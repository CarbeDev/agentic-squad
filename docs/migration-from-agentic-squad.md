# Migration Guide: Upstream Agentic Squad → CarbeTech Factory

CarbeTech Factory preserves full backward compatibility with upstream `agentic-squad` so existing single-repo squads continue working during migration.

## What Continues Working Unchanged

- `squad/render.py`, `squad/render.sh`, `squad/apply.sh`, `squad/update.sh`
- The 10 upstream bot definitions in `squad/bots/`
- `.factory/project.yaml` and `.factory/policy.yaml` inside existing repositories
- `templates/.github/workflows/factory-guard.yml`
- `examples/la-douloureuse/`
- `tests/test.sh` (all 61 upstream checks)

## Step-by-Step Migration to Multi-Project CarbeTech Factory

1. **Install Nix / Python environment** via `flake.nix` (`nix develop`) or `pip install -e ".[dev]"`.
2. **Create `config/organization.yaml`** with your Founder identity, leadership configuration (Alexandra, Sofia, Thomas), global concurrency limits, and optional Agora / Burnary export paths.
3. **Register each existing repository** as a declarative file under `config/projects/<id>.yaml`:
   - Map `repo`, `product`, `paths`, `commands` from your legacy `.factory/project.yaml`.
   - Choose `enabled_workflows`, `priority`, `max_concurrency`, `budgets`, `agent_overrides`, and `policy_overrides`.
   - Replace `bot_prefix` duplicated squads with the shared organization-wide worker pool.
4. **Upgrade Governance:**
   - Move critical rules into `config/policies.yaml` so they are enforced programmatically outside the LLM.
   - Keep `factory-guard.yml` in every target repo and optionally add `templates/.github/workflows/carbetech-policy-guard.yml`.
5. **Render Shared Organization Bots:**
   ```bash
   python3 -m factory validate --config config
   python3 -m factory render --config config --out .rendered/carbetech-factory
   ```
6. **Configure Foundry Automation:**
   - Deploy via Bedrock (`install/foundry/foundry-module.nix`) or systemd timers (`install/foundry/carbetech-factory-tick.timer`).
7. **Retire Per-Repo Bot Prefixes** once the shared dynamic worker pool is handling all registered projects cleanly.
