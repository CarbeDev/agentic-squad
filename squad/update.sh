#!/usr/bin/env bash
# Update the kit on the server from its source repo (run on the server, as orca).
#   update.sh check   compare the installed kit with the latest version; changes nothing
#   update.sh apply   replace the installed kit with it, keeping a backup next to it
# After `apply`, the foreman renders and applies the squad again ("sync").
#
# KIT_SOURCE  the kit's GitHub repo (default yoanbernabeu/agentic-squad): its latest release,
#             or its main branch if it has none yet.
# KIT_FROM    a folder holding the new kit, instead of downloading it (tests, forks offline).
set -euo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${SQUAD_HOME:-$HOME/.squad}"
SRC="${KIT_SOURCE:-yoanbernabeu/agentic-squad}"
mode="${1:-check}"
case "$mode" in check|apply) ;; *) echo "usage: update.sh check|apply" >&2; exit 1 ;; esac
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

# 1. Get the new kit.
if [ -n "${KIT_FROM:-}" ]; then
  NEW="$KIT_FROM"; ref="local"
else
  ref=$(curl -fsSL "https://api.github.com/repos/$SRC/releases/latest" 2>/dev/null \
    | python3 -c 'import sys,json; print(json.load(sys.stdin)["tag_name"])' 2>/dev/null || echo main)
  NEW="$TMP/new"; mkdir -p "$NEW"
  curl -fsSL "https://codeload.github.com/$SRC/tar.gz/$ref" | tar -xz -C "$NEW" --strip-components=1 \
    || { echo "update.sh: could not download $SRC@$ref" >&2; exit 1; }
fi
installed=$(cat "$KIT/.kit-version" 2>/dev/null || echo "unknown")

# 2. Compare, file by file.
files() { (cd "$1" && find . -type f ! -path './.git/*' ! -name .kit-version | sed 's|^\./||' | sort); }
files "$KIT" > "$TMP/old.txt"; files "$NEW" > "$TMP/new.txt"
{
  comm -13 "$TMP/old.txt" "$TMP/new.txt" | sed 's/^/added   /'
  comm -23 "$TMP/old.txt" "$TMP/new.txt" | sed 's/^/removed /'
  comm -12 "$TMP/old.txt" "$TMP/new.txt" | while IFS= read -r f; do
    cmp -s "$KIT/$f" "$NEW/$f" || echo "changed $f"
  done
} > "$TMP/diff.txt"

echo "Kit source: $SRC · installed: $installed · latest: $ref"
if [ ! -s "$TMP/diff.txt" ]; then
  echo "UP TO DATE: nothing to update."
  exit 0
fi

section() { # title, path pattern
  local lines; lines=$(grep -E "^[a-z]+ +($2)" "$TMP/diff.txt" || true)
  [ -n "$lines" ] && { echo; echo "## $1"; echo "$lines" | sed 's/^/- /'; }
  return 0
}
section "The squad (bots, labels, automations): applied by a sync" "squad/"
section "Your repo: copy these by hand, from templates/ to the root of the repo" "templates/\.github/"
section "Your profile: new or changed options, see the changelog" "templates/\.factory/"
section "The server: run by hand, as root (install/bootstrap.sh is safe to run again)" "install/"
others=$(grep -cvE "^[a-z]+ +(squad/|templates/|install/)" "$TMP/diff.txt" || true)
[ "$others" -gt 0 ] && { echo; echo "## Other files (docs, website, skill): $others"; }

if [ -f "$NEW/CHANGELOG.md" ]; then
  news=$(diff "$KIT/CHANGELOG.md" "$NEW/CHANGELOG.md" 2>/dev/null | sed -n 's/^> //p' || true)
  [ -n "$news" ] && { echo; echo "## What's new (changelog)"; echo "$news"; }
fi

# 3. The new kit must render this repo's profile, or the squad would break on the next sync.
CLONE="$(cat "$OUT/clone" 2>/dev/null || true)"
if [ -n "$CLONE" ]; then
  if ! err=$(python3 "$NEW/squad/render.py" --project "$CLONE" --out "$TMP/render" --kit "$KIT" 2>&1 >/dev/null); then
    echo; echo "BLOCKED: the new kit cannot render your profile. Fix .factory/ first:"; echo "$err"
    exit 3
  fi
fi

if [ "$mode" = check ]; then
  echo; echo "UPDATE AVAILABLE: run 'update.sh apply' to install it."
  exit 0
fi

# 4. Apply: the old kit is kept, so going back is one move.
backup="$KIT.bak-$(date +%Y%m%d-%H%M%S)"
rm -rf "$KIT.new"; cp -R "$NEW" "$KIT.new"
mv "$KIT" "$backup"
mv "$KIT.new" "$KIT"
echo "$ref" > "$KIT/.kit-version"
echo; echo "UPDATED to $ref. Previous kit kept in $backup. Next: sync the squad."
