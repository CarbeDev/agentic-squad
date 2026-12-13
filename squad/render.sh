#!/usr/bin/env bash
# Refresh the reference clone and render the squad into ~/.squad (run on the server, as orca).
# Usage: render.sh [<repo-clone>]   (default: the clone named in ~/.squad/clone)
set -euo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${SQUAD_HOME:-$HOME/.squad}"
CLONE="${1:-$(cat "$OUT/clone" 2>/dev/null || true)}"
[ -n "$CLONE" ] && [ -d "$CLONE/.git" ] || { echo "render.sh: give the path of the repo clone" >&2; exit 1; }
git -C "$CLONE" pull --ff-only --quiet
mkdir -p "$OUT"
echo "$CLONE" > "$OUT/clone"
python3 "$KIT/squad/render.py" --project "$CLONE" --out "$OUT" --kit "$KIT"
