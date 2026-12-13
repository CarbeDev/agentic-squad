#!/usr/bin/env bash
# Sign gh in (as the orca user) with a fine-grained token typed at the keyboard, never displayed.
# Usage: gh-login.sh [<owner/repo>]   (only used in the prompt, as a reminder)
set -euo pipefail
repo="${1:-your repo}"
read -rsp "Paste the GitHub fine-grained token (limited to $repo), then Enter: " token; echo
printf '%s' "$token" | gh auth login --hostname github.com --with-token
unset token
gh auth setup-git
gh config set git_protocol https
gh auth status
git config --global user.name  >/dev/null || git config --global user.name  "agentic-squad"
git config --global user.email >/dev/null || git config --global user.email "agentic-squad@users.noreply.github.com"
echo "✅ GitHub signed in."
