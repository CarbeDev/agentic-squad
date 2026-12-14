# Foundry Deployment Guide

CarbeTech runs its production factory on **Foundry**, a server declaratively provisioned through the separate **Bedrock** infrastructure repository.

CarbeTech Factory integrates cleanly with Foundry/Bedrock **without embedding any host IPs, Tailscale addresses, SSH keys, or runtime secrets** in this repository.

## Separation of Production Runtime and Development Workspace

For factory self-management safety:
- The running production factory lives in `/srv/carbetech-factory` (read-only code checkout owned by root or deploy user) with durable execution state in `/var/lib/carbetech-factory` (or `.factory-state/`).
- Development of the factory's next version MUST occur in separate ephemeral workspaces and pull requests.
- Agents are strictly prohibited from deploying changes to the active Foundry factory runtime (`self_management.allow_self_deploy: false`).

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
  tickInterval = "2min";
};
```

## Option B: Ubuntu 24.04 Host with Bootstrap + Systemd Units

1. Provision Orca, Tailscale, `gh`, and Nix on Foundry using `install/bootstrap.sh`:
   ```bash
   TS_HOSTNAME=foundry INSTALL_NIX=1 bash install/bootstrap.sh
   ```
2. Check out CarbeTech Factory into `/srv/carbetech-factory` and create `/etc/carbetech-factory/runtime.env` (`chmod 0600`, owned by `orca:orca`) containing only non-committed runtime variables:
   ```ini
   CARBETECH_FOUNDER_GITHUB=<founder-github-login>
   # Optional Agora (Mattermost) incoming webhook:
   # AGORA_WEBHOOK_URL=https://agora.example.invalid/hooks/...
   ```
3. Install the provided systemd units from `install/foundry/`:
   - `carbetech-factory.service` & `carbetech-factory-tick.timer` (scheduler tick every 2 minutes)
   - `carbetech-factory-report.service` & `carbetech-factory-report.timer` (Alexandra's weekday 18:00 Europe/Paris report)
4. Enable and verify:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now carbetech-factory-tick.timer carbetech-factory-report.timer
   sudo -iu orca carbetech-factory status --config /srv/carbetech-factory/config
   ```

## Emergency Operations on Foundry

- **Pause a single project:** `carbetech-factory pause <project-id> --reason "investigating deploy"`
- **Resume a project:** `carbetech-factory resume <project-id>`
- **Global emergency stop:** `carbetech-factory stop --reason "incident"`
- **Clear emergency stop:** `carbetech-factory unstop`
