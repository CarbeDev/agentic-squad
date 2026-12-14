# Example Bedrock / NixOS declarative module for running CarbeTech Factory on Foundry.
# Import this module from the Bedrock infrastructure repository and supply
# host-specific values and sops/agenix secret file paths there (NEVER commit secrets here).
{ config, lib, pkgs, ... }:

let
  cfg = config.services.carbetechFactory;
in
{
  options.services.carbetechFactory = {
    enable = lib.mkEnableOption "CarbeTech Factory autonomous software production service";

    user = lib.mkOption {
      type = lib.types.str;
      default = "orca";
      description = "Dedicated unprivileged Unix account running Orca and CarbeTech Factory.";
    };

    package = lib.mkOption {
      type = lib.types.package;
      description = "CarbeTech Factory flake package (inputs.carbetech-factory.packages.${pkgs.system}.default).";
    };

    configDir = lib.mkOption {
      type = lib.types.path;
      default = "/srv/carbetech-factory/config";
      description = "Path to the version-controlled CarbeTech Factory configuration directory.";
    };

    stateDir = lib.mkOption {
      type = lib.types.path;
      default = "/var/lib/carbetech-factory";
      description = "Durable execution-state and metrics export directory (separate from development worktrees).";
    };

    environmentFile = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      description = "Secret environment file provisioned by Bedrock (e.g. sops-nix/agenix) containing AGORA_WEBHOOK_URL, approval key, etc.";
    };

    enableSystemdTick = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Optional fallback systemd tick timer. Leave false when Orca automations drive execution natively via `carbetech-factory precheck` / `claim`.";
    };

    tickInterval = lib.mkOption {
      type = lib.types.str;
      default = "2min";
      description = "Interval between organization-wide scheduler ticks when enableSystemdTick is true.";
    };
  };

  config = lib.mkIf cfg.enable {
    nix.settings.experimental-features = [ "nix-command" "flakes" ];

    # Expose `carbetech-factory` globally so Orca automations can call
    # `carbetech-factory precheck` / `claim` / `heartbeat` / `release` natively.
    environment.systemPackages = [ cfg.package ];

    users.users.${cfg.user} = {
      isNormalUser = true;
      home = "/home/${cfg.user}";
      description = "Orca and CarbeTech Factory runtime user";
    };

    systemd.tmpfiles.rules = [
      "d ${cfg.stateDir} 0750 ${cfg.user} ${cfg.user} -"
    ];

    systemd.services.carbetech-factory-tick = lib.mkIf cfg.enableSystemdTick {
      description = "CarbeTech Factory organization-wide scheduling tick (optional fallback)";
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      serviceConfig = {
        Type = "oneshot";
        User = cfg.user;
        WorkingDirectory = cfg.stateDir;
        ExecStart = "${cfg.package}/bin/carbetech-factory tick --config ${cfg.configDir}";
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectSystem = "strict";
        ReadWritePaths = [ cfg.stateDir "/home/${cfg.user}/.orca" ];
      } // lib.optionalAttrs (cfg.environmentFile != null) {
        EnvironmentFile = cfg.environmentFile;
      };
    };

    systemd.timers.carbetech-factory-tick = lib.mkIf cfg.enableSystemdTick {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "1min";
        OnUnitActiveSec = cfg.tickInterval;
        RandomizedDelaySec = "15s";
      };
    };
  };
}
