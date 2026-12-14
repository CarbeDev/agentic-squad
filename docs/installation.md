# Installation Guide

CarbeTech Factory can be installed reproducibly with **Nix** (recommended) or using a standard Python 3.11+ environment.

## Option 1: Reproducible Installation via Nix (Recommended)

### Prerequisites
- Nix with flakes enabled (`nix-command flakes`)
- Git
- Orca (`orca-ide`) and GitHub CLI (`gh`) for live execution (not required for offline validation or `demo`)

### Steps

```bash
git clone <your-carbetech-factory-repo>
cd carbetech-factory

# Enter the reproducible development & runtime shell
nix --extra-experimental-features "nix-command flakes" develop

# Verify configuration-as-code integrity
python3 -m factory validate --config config

# Render organization-wide Orca bot definitions
python3 -m factory render --config config --out .rendered/carbetech-factory

# Run the offline end-to-end demonstration
python3 -m factory demo --config config

# Run all automated tests
pytest -v
```

You can also run the flake package directly without entering the shell:

```bash
nix --extra-experimental-features "nix-command flakes" run . -- validate --config config
nix --extra-experimental-features "nix-command flakes" run . -- demo --config config
```

## Option 2: Standard Python Installation

### Prerequisites
- Python 3.11+
- `bash`, `git`, `jq`, `yq` (mikefarah v4, needed for `tests/test.sh` and `factory-guard.yml`)

### Steps

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

carbetech-factory validate --config config
carbetech-factory demo --config config
bash tests/test.sh && pytest -v
```

## Connecting Live Credentials (Operator Step)

For live GitHub & Orca execution (never committed to git):
1. Authenticate `gh` with fine-grained tokens scoped to registered repositories (`install/gh-login.sh`).
2. Register provider accounts in Orca (`orca-ide account add --agent claude`, `codex`, `gemini` as installed).
3. Optionally configure Agora webhook notifications via `AGORA_WEBHOOK_URL` in your runtime environment file (see [Foundry Deployment Guide](foundry-deployment.md)).
