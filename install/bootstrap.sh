#!/usr/bin/env bash
# Prepare an Ubuntu 24.04 server to run Orca headless for an agentic squad.
# Idempotent: run it as many times as you like.
#
# Usage (as root on the server):
#   bash bootstrap.sh                                  # prints a Tailscale login link, then stops
#   bash bootstrap.sh                                  # run again once the server joined your tailnet
#   TS_AUTHKEY=tskey-... bash bootstrap.sh             # or join the tailnet without the link
#
# Options (environment variables):
#   SQUAD_MODEL   default model for every agent        (default: claude-opus-5-5)
#   NODE_MAJOR    install this Node.js major version   (default: none)
#   EXTRA_APT     extra apt packages for your stack    (default: none)
#   INSTALL_NIX   install Nix with flakes enabled (1)  (default: 0)
#   TS_HOSTNAME   the server's name in your tailnet    (default: foundry)
set -euo pipefail

ORCA_VERSION="1.4.308"
ORCA_SHA256_X64="c26a4e9a168b1d57b18cf6de91e39fe30b6225bca68c266c59e4e8e6e48e55ad"
ORCA_SHA256_ARM64="81a13ab80d1de43b91ccc1bb713c7da0c431f8d058603a1eb78ebb6e870a23b2"
ORCA_USER="orca"
ORCA_PORT="6768"
SQUAD_MODEL="${SQUAD_MODEL:-claude-opus-5-5}"
NODE_MAJOR="${NODE_MAJOR:-}"
EXTRA_APT="${EXTRA_APT:-}"
INSTALL_NIX="${INSTALL_NIX:-0}"
TS_HOSTNAME="${TS_HOSTNAME:-agentic-squad}"

log() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "Run me as root." >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive

# --- 1. System packages ------------------------------------------------------
log "System packages"
apt-get update -qq
# shellcheck disable=SC2086 # EXTRA_APT is a list of package names
apt-get install -y -qq ca-certificates curl git jq unzip gnupg build-essential python3 python3-yaml $EXTRA_APT >/dev/null

# --- 2. Node.js (only if the project needs it) -------------------------------
if [ -n "$NODE_MAJOR" ]; then
  if ! command -v node >/dev/null || [ "$(node -p 'process.versions.node.split(".")[0]')" != "$NODE_MAJOR" ]; then
    log "Node.js $NODE_MAJOR"
    curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | bash - >/dev/null
    apt-get install -y -qq nodejs >/dev/null
  fi
  corepack enable >/dev/null 2>&1 || npm install -g corepack >/dev/null
fi

# --- 2b. Nix (optional reproducible execution environments) ------------------
if [ "$INSTALL_NIX" = "1" ] && ! command -v nix >/dev/null 2>&1; then
  log "Nix (multi-user daemon with flakes)"
  curl -fsSL https://nixos.org/nix/install | sh -s -- --daemon --yes >/dev/null
  mkdir -p /etc/nix
  grep -q 'experimental-features' /etc/nix/nix.conf 2>/dev/null || \
    echo 'experimental-features = nix-command flakes' >> /etc/nix/nix.conf
fi

# --- 3. GitHub CLI -----------------------------------------------------------
if ! command -v gh >/dev/null; then
  log "GitHub CLI"
  install -d -m 0755 /etc/apt/keyrings
  curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /etc/apt/keyrings/githubcli-archive-keyring.gpg
  chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
    > /etc/apt/sources.list.d/github-cli.list
  apt-get update -qq && apt-get install -y -qq gh >/dev/null
fi

# --- 4. A dedicated user (Orca never runs as root) ---------------------------
if ! id "$ORCA_USER" >/dev/null 2>&1; then
  log "User $ORCA_USER"
  useradd --create-home --shell /bin/bash "$ORCA_USER"
fi
loginctl enable-linger "$ORCA_USER"   # the user service survives logouts
ORCA_UID="$(id -u "$ORCA_USER")"
as_orca() {
  sudo -iu "$ORCA_USER" env XDG_RUNTIME_DIR="/run/user/$ORCA_UID" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$ORCA_UID/bus" \
    PATH="/home/$ORCA_USER/.local/bin:/opt/orca-server/bin:/usr/local/bin:/usr/bin:/bin" bash -lc "$1"
}
for _ in $(seq 1 20); do [ -S "/run/user/$ORCA_UID/bus" ] && break; sleep 0.5; done

# --- 5. Orca server (pinned version, checked checksum) -----------------------
installed="$(cat /opt/orca-server/.version 2>/dev/null || true)"
if [ "$installed" != "$ORCA_VERSION" ]; then
  log "Orca server v$ORCA_VERSION"
  case "$(uname -m)" in
    x86_64)  arch=x64;   sha="$ORCA_SHA256_X64" ;;
    aarch64) arch=arm64; sha="$ORCA_SHA256_ARM64" ;;
    *) echo "Unsupported architecture: $(uname -m)" >&2; exit 1 ;;
  esac
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/orca.tar.gz" \
    "https://github.com/stablyai/orca/releases/download/v$ORCA_VERSION/orca-server-linux-$arch.tar.gz"
  echo "$sha  $tmp/orca.tar.gz" | sha256sum --check --quiet
  rm -rf /opt/orca-server && mkdir -p /opt/orca-server
  tar -xzf "$tmp/orca.tar.gz" -C /opt/orca-server --strip-components=1
  echo "$ORCA_VERSION" > /opt/orca-server/.version
  rm -rf "$tmp"
fi
ln -sf /opt/orca-server/bin/orca-ide /usr/local/bin/orca-ide   # on Linux the CLI is orca-ide

# gh-login.sh, copied next to this script, goes to the orca user's home (run there as that user).
here="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$here/gh-login.sh" ]; then
  install -o "$ORCA_USER" -g "$ORCA_USER" -m 0755 "$here/gh-login.sh" "/home/$ORCA_USER/gh-login.sh"
fi

# --- 6. Claude Code, for the orca user ---------------------------------------
if ! as_orca 'command -v claude' >/dev/null 2>&1; then
  log "Claude Code"
  as_orca 'curl -fsSL https://claude.ai/install.sh | bash' >/dev/null
fi
# Default model for every bot and worker, merged into settings.json (Orca writes its hooks there too).
# Plain `sudo -u ... bash -c` keeps the nested quotes intact.
sudo -u "$ORCA_USER" -H env SQUAD_MODEL="$SQUAD_MODEL" bash -c \
  'mkdir -p "$HOME/.claude"; f="$HOME/.claude/settings.json"; [ -f "$f" ] || echo "{}" > "$f"; tmp=$(mktemp) && jq --arg m "$SQUAD_MODEL" ".model = \$m" "$f" > "$tmp" && mv "$tmp" "$f"'

# --- 7. Tailscale ------------------------------------------------------------
if ! command -v tailscale >/dev/null; then
  log "Tailscale"
  curl -fsSL https://tailscale.com/install.sh | sh >/dev/null
fi
systemctl enable --now tailscaled >/dev/null 2>&1 || true
ts_ip="$(tailscale ip -4 2>/dev/null || true)"
if [ -z "$ts_ip" ]; then
  log "Joining your tailnet"
  if [ -n "${TS_AUTHKEY:-}" ]; then
    tailscale up --authkey="$TS_AUTHKEY" --hostname="$TS_HOSTNAME"
  else
    timeout 15 tailscale up --hostname="$TS_HOSTNAME" 2>&1 || true
    echo
    echo "👉 Open the link above to add this server to your tailnet, then run this script again."
    exit 0
  fi
  ts_ip="$(tailscale ip -4)"
fi
echo "Tailscale: $TS_HOSTNAME = $ts_ip"

# --- 8. Orca service (listens on the Tailscale IP only) ----------------------
log "Orca service on $ts_ip:$ORCA_PORT"
as_orca "orca-ide serve service install --port $ORCA_PORT --bind $ts_ip --pairing-address $ts_ip --command /opt/orca-server/bin/orca-ide"
for _ in $(seq 1 30); do as_orca 'orca-ide status' >/dev/null 2>&1 && break; sleep 2; done
as_orca 'orca-ide serve service status; orca-ide status' || true

log "Done"
cat <<MSG
Server ready on $ts_ip. Still to do, as the $ORCA_USER user (the install-squad skill walks you through it):
  - Claude account:  sudo -iu $ORCA_USER orca-ide account add --agent claude, then account select
  - GitHub token:    sudo -iu $ORCA_USER bash ~/gh-login.sh <owner/repo>
  - Pair your Orca:  sudo -iu $ORCA_USER orca-ide pair --address $ts_ip
MSG
