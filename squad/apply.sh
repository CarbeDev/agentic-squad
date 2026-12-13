#!/usr/bin/env bash
# Install the rendered squad: every existing bot gets its SOUL.md, the repo gets its labels.
# Bots that don't exist yet are listed: the foreman offers them, the owner accepts the cards.
# Run on the server, as orca, after render.sh. Idempotent.
set -euo pipefail
OUT="${SQUAD_HOME:-$HOME/.squad}"
BOTS="${ORCA_BOTS_DIR:-$HOME/.orca/bots}"
[ -d "$OUT/bots" ] || { echo "apply.sh: nothing rendered in $OUT, run render.sh first" >&2; exit 1; }
repo="$(python3 -c 'import sys,yaml; print(yaml.safe_load(open(sys.argv[1]))["repo"])' "$OUT/project.yaml")"

missing=()
for dir in "$OUT"/bots/*/; do
  name="$(basename "$dir")"
  if [ -d "$BOTS/$name" ]; then
    cp "$dir/SOUL.md" "$BOTS/$name/SOUL.md"
    echo "✅ SOUL installed: $name"
  else
    missing+=("$name")
  fi
done

python3 - "$OUT/labels.yaml" <<'PY' | while IFS=$'\t' read -r name color desc; do
import sys, yaml
for l in yaml.safe_load(open(sys.argv[1]))["labels"]:
    print(f'{l["name"]}\t{l["color"]}\t{l["description"]}')
PY
  gh label create "$name" -R "$repo" --color "$color" --description "$desc" --force >/dev/null
  echo "🏷️  label: $name"
done

if [ ${#missing[@]} -gt 0 ]; then
  echo "⏳ bots to create first: ${missing[*]}"
  exit 2
fi
echo "Squad applied to $repo."
