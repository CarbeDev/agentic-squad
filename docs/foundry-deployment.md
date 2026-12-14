# Foundry Deployment Guide

CarbeTech runs its production factory on **Foundry**, a server declaratively provisioned through the separate **Bedrock** infrastructure repository.

CarbeTech Factory integrates cleanly with Foundry/Bedrock **without embedding any host IPs, Tailscale addresses, SSH keys, or runtime secrets** in this repository.

## Separation of Production Runtime and Development Workspace

For factory self-management safety:
- The running production factory lives in `/srv/carbetech-factory` (read-only code checkout owned by root or deploy user) with durable execution state in `/var/lib/carbetech-factory` (or `.factory-state/`).
- Development of the factory's next version MUST occur in separate ephemeral workspaces and pull requests.
- Agents are strictly prohibited from deploying changes to the active Foundry factory runtime (`self_management.allow_self_deploy: false`).

## Primary Scheduling Model: Native Orca Automations

On Foundry, **Orca automations** (`automations.yaml` rendered by `carbetech-factory render`) drive all bot wakeups natively — no separate daemon or systemd tick timer is required.

Each shared role automation runs a zero-LLM-cost `precheck`:
```bash
carbetech-factory precheck --config config --role <role>
```
`precheck` opportunistically recovers expired leases and exits `0` **only** when eligible work exists for `<role>` across all active projects after enforcing global/per-project concurrency limits, fairness/anti-starvation scoring, cross-project dependencies, budget caps, project pause state, provider quota cooldowns, and emergency stop. When Orca wakes the bot, the bot runs `carbetech-factory claim --role <role>` to acquire an atomic SQLite lease, executes its work, renews long leases with `heartbeat`, and finishes via the unified `carbetech-factory finalize --execution-id <id>` pipeline (shared identically with `tick`).

## Option A: Declarative NixOS / Bedrock Integration (Recommended)

Reference the example module at [install/foundry/foundry-module.nix](../install/foundry/foundry-module.nix) from Bedrock:

```nix
# Inside Bedrock's Foundry host configuration:
imports = [
  inputs.carbetech-factory.outPath + "/install/foundry/foundry-module.nix"
];

services.carbetechFactory = {
  enable = true;
  user = "orca";
  package = inputs.carbetech-factory.packages.${pkgs.system}.default;
  configDir = "/srv/carbetech-factory/config";
  stateDir = "/var/lib/carbetech-factory";
  # Provisioned by sops-nix / agenix in Bedrock — NEVER committed to git
  environmentFile = config.sops.secrets."carbetech-factory-env".path;
  # Orca automations trigger `carbetech-factory precheck`/`claim` natively (no systemd tick needed)
  enableSystemdTick = false;
};
```

## Option B: Ubuntu 24.04 Host with Bootstrap + Orca Automations

1. Provision Orca, Tailscale, `gh`, and Nix on Foundry using `install/bootstrap.sh`:
   ```bash
   TS_HOSTNAME=foundry INSTALL_NIX=1 bash install/bootstrap.sh
   ```
2. Check out CarbeTech Factory into `/srv/carbetech-factory`, render the shared Orca bots and automations, and register them in Orca:
   ```bash
   sudo -iu orca carbetech-factory render --config /srv/carbetech-factory/config --out /home/orca/.squad-org
   ```
3. Create `/etc/carbetech-factory/runtime.env` (`chmod 0600`, owned by `orca:orca`) containing only non-committed runtime variables:
   ```ini
   CARBETECH_FOUNDER_GITHUB=<founder-github-login>
   # Mandatory HMAC signing key for approvals & stage attestations (>= 32 chars; factory refuses to start without it):
   CARBETECH_APPROVAL_SECRET=<openssl-rand-hex-32>
   # Optional Agora (Mattermost) incoming webhook:
   # AGORA_WEBHOOK_URL=https://agora.example.invalid/hooks/...
   ```
4. *(Optional)* If you want headless batch scheduling or scheduled daily reporting outside Orca automations, systemd units are also provided in `install/foundry/` (`carbetech-factory-tick.timer` and `carbetech-factory-report.timer`).

## Emergency Operations on Foundry

- **Pause a single project:** `carbetech-factory pause <project-id> --reason "investigating deploy"`
- **Resume a project:** `carbetech-factory resume <project-id>`
- **Global emergency stop:** `carbetech-factory stop --reason "incident"`
- **Clear emergency stop:** `carbetech-factory unstop`
