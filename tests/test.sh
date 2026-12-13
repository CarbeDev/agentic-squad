#!/usr/bin/env bash
# The kit's own tests. Needs: bash, git, python3 with PyYAML, yq (mikefarah v4).
#   uv run --no-project --with pyyaml bash tests/test.sh
set -euo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
pass=0; fail=0
ok()  { pass=$((pass + 1)); printf '  \033[32m✓\033[0m %s\n' "$1"; }
ko()  { fail=$((fail + 1)); printf '  \033[31m✗\033[0m %s\n' "$1"; }
check() { if eval "$2" >/dev/null 2>&1; then ok "$1"; else ko "$1"; fi; }

echo "Shell scripts"
for f in "$KIT"/install/*.sh "$KIT"/squad/*.sh "$KIT"/tests/*.sh; do
  check "bash -n $(basename "$f")" "bash -n '$f'"
done

echo "Render the example project"
mkdir -p "$TMP/ld"; cp -R "$KIT/examples/la-douloureuse/.factory" "$TMP/ld/"
check "render succeeds" "python3 '$KIT/squad/render.py' --project '$TMP/ld' --out '$TMP/out' --clone /home/orca/projects/la-douloureuse --kit /home/orca/agentic-squad"
check "10 bots rendered" "[ \$(ls -d '$TMP'/out/bots/*/ | wc -l) -eq 10 ]"
check "no placeholder left" "! grep -rn '{{' '$TMP/out'"
check "bots write in French" "grep -q 'You write \*\*in French\*\*' '$TMP/out/bots/dev/SOUL.md'"
check "COMMON appended to roles" "grep -q 'Rules shared by the whole squad' '$TMP/out/bots/review/SOUL.md'"
check "foreman has no COMMON" "! grep -q 'Rules shared by the whole squad' '$TMP/out/bots/foreman/SOUL.md'"
check "dev runs every project command" "grep -q 'pnpm install --frozen-lockfile && pnpm check && pnpm test && pnpm build' '$TMP/out/bots/dev/SOUL.md'"
check "project policy wins over the default" "grep -q localStorage '$TMP/out/policy.yaml'"
check "every precheck targets the repo" "python3 -c 'import yaml,sys; d=yaml.safe_load(open(sys.argv[1])); assert all(\"-R yoanbernabeu/la-douloureuse \" in a[\"precheck\"] for a in d[\"automations\"])' '$TMP/out/automations.yaml'"
check "automations parse" "python3 -c 'import yaml,sys; d=yaml.safe_load(open(sys.argv[1])); assert len(d[\"automations\"])==10' '$TMP/out/automations.yaml'"
check "every automation's bot exists" "python3 -c 'import yaml,sys,os; d=yaml.safe_load(open(sys.argv[1])); assert all(os.path.isdir(os.path.join(sys.argv[2],a[\"bot\"])) for a in d[\"automations\"])' '$TMP/out/automations.yaml' '$TMP/out/bots'"

echo "Render the blank template"
mkdir -p "$TMP/tpl"; cp -R "$KIT/templates/.factory" "$TMP/tpl/"
check "template renders" "python3 '$KIT/squad/render.py' --project '$TMP/tpl' --out '$TMP/out2'"
check "default policy used" "grep -q 'stored user data' '$TMP/out2/policy.yaml'"
check "optional build step skipped cleanly" "sed -i.bak 's/^  build: .*/  build: \"\"/' '$TMP/tpl/.factory/project.yaml' && python3 '$KIT/squad/render.py' --project '$TMP/tpl' --out '$TMP/out3' && grep -q 'npm ci && npm run lint && npm test\`' '$TMP/out3/bots/dev/SOUL.md'"

echo "Bot prefix"
mkdir -p "$TMP/pre"; cp -R "$KIT/examples/la-douloureuse/.factory" "$TMP/pre/"
printf 'bot_prefix: ld\n' >> "$TMP/pre/.factory/project.yaml"
check "prefixed render succeeds" "python3 '$KIT/squad/render.py' --project '$TMP/pre' --out '$TMP/outp' | grep -q 'foreman: ld-foreman'"
check "every bot is prefixed" "[ \$(ls -d '$TMP'/outp/bots/ld-*/ | wc -l) -eq 10 ]"
check "automations target prefixed bots" "python3 -c 'import yaml,sys,os; d=yaml.safe_load(open(sys.argv[1])); assert all(a[\"bot\"].startswith(\"ld-\") and os.path.isdir(os.path.join(sys.argv[2],a[\"bot\"])) for a in d[\"automations\"])' '$TMP/outp/automations.yaml' '$TMP/outp/bots'"
check "foreman skips itself by its prefixed name" "grep -q 'except \`ld-foreman\`' '$TMP/outp/bots/ld-foreman/SOUL.md'"
sed -i.bak 's/^bot_prefix: ld/bot_prefix: \"Bad Prefix\"/' "$TMP/pre/.factory/project.yaml"
check "rejects an invalid prefix" "! python3 '$KIT/squad/render.py' --project '$TMP/pre' --out '$TMP/outq'"

echo "Large diff threshold"
check "default threshold is 1000" "grep -q 'exceeds 1000 lines' '$TMP/out2/policy.yaml'"
mkdir -p "$TMP/thr"; cp -R "$KIT/examples/la-douloureuse/.factory" "$TMP/thr/"
printf 'large_diff_lines: 1500\n' >> "$TMP/thr/.factory/project.yaml"
check "custom threshold reaches the policy" "python3 '$KIT/squad/render.py' --project '$TMP/thr' --out '$TMP/outt' && grep -q 'exceeds 1500 lines' '$TMP/outt/policy.yaml'"
check "no placeholder left in the policy" "! grep -q '{{' '$TMP/outt/policy.yaml'"
sed -i.bak 's/^large_diff_lines: 1500/large_diff_lines: lots/' "$TMP/thr/.factory/project.yaml"
check "rejects a non-number threshold" "! python3 '$KIT/squad/render.py' --project '$TMP/thr' --out '$TMP/outu'"

echo "Render refuses a broken profile"
mkdir -p "$TMP/bad/.factory"
printf 'repo: not-a-repo\nproduct: X\nowner: A\nlanguage: English\nagent: claude\nmodel: m\ncommands: {test: t}\n' > "$TMP/bad/.factory/project.yaml"
check "rejects a malformed repo" "! python3 '$KIT/squad/render.py' --project '$TMP/bad' --out '$TMP/o4'"
printf 'repo: a/b\nproduct: X\nowner: A\nagent: claude\nmodel: m\ncommands: {test: t}\n' > "$TMP/bad/.factory/project.yaml"
check "rejects a missing language" "! python3 '$KIT/squad/render.py' --project '$TMP/bad' --out '$TMP/o5'"
printf 'repo: a/b\nproduct: X\nowner: A\nlanguage: English\nagent: claude\nmodel: m\n' > "$TMP/bad/.factory/project.yaml"
check "rejects a missing test command" "! python3 '$KIT/squad/render.py' --project '$TMP/bad' --out '$TMP/o6'"
check "no profile, clear error" "{ python3 '$KIT/squad/render.py' --project '$TMP/nothing' --out '$TMP/o7' 2>&1 || true; } | grep -q 'templates/.factory/project.yaml'"

echo "Update the kit"
U="$TMP/upd"; mkdir -p "$U/home/.squad"
(cd "$KIT" && git ls-files -z -co --exclude-standard | xargs -0 tar -cf - ) | { mkdir -p "$U/kit" && tar -xf - -C "$U/kit"; }
cp -R "$U/kit" "$U/new"
echo "$TMP/ld" > "$U/home/.squad/clone"
upd() { SQUAD_HOME="$U/home/.squad" KIT_FROM="$U/new" bash "$U/kit/squad/update.sh" "$@"; }
check "up to date when nothing changed" "upd check | grep -q 'UP TO DATE'"
echo "# changed" >> "$U/new/squad/bots/dev/SOUL.md"
echo "# changed" >> "$U/new/templates/.github/workflows/factory-guard.yml"
printf -- '- A new thing.\n' >> "$U/new/CHANGELOG.md"
upd check > "$U/report.txt" || true
check "check finds the changed bot" "grep -q 'changed squad/bots/dev/SOUL.md' '$U/report.txt'"
check "check lists the repo file to copy" "grep -A1 'Your repo' '$U/report.txt' | grep -q 'factory-guard.yml'"
check "check shows the changelog" "grep -q 'A new thing' '$U/report.txt'"
check "check changes nothing" "upd check >/dev/null && ! grep -q '# changed' '$U/kit/squad/bots/dev/SOUL.md'"
cp -R "$U/new" "$U/broken"; sed -i.bak 's/^REQUIRED = \[/REQUIRED = ["a_new_field", /' "$U/broken/squad/render.py"
{ SQUAD_HOME="$U/home/.squad" KIT_FROM="$U/broken" bash "$U/kit/squad/update.sh" apply || true; } > "$U/blocked.txt" 2>&1
check "blocks a kit that cannot render the profile" "grep -q 'BLOCKED' '$U/blocked.txt' && grep -q 'a_new_field' '$U/blocked.txt'"
check "a blocked update changes nothing" "! grep -q '# changed' '$U/kit/squad/bots/dev/SOUL.md'"
check "apply installs the new kit" "upd apply | grep -q UPDATED && grep -q '# changed' '$U/kit/squad/bots/dev/SOUL.md'"
check "apply keeps a backup" "ls -d '$U'/kit.bak-* && ! grep -q '# changed' '$U'/kit.bak-*/squad/bots/dev/SOUL.md"
check "up to date after apply" "upd check | grep -q 'UP TO DATE'"

echo "factory-guard"
yq '.jobs.guard.steps[1].run' "$KIT/templates/.github/workflows/factory-guard.yml" > "$TMP/guard.sh"
G="$TMP/repo"; git init -q -b main "$G"; cd "$G"
git config user.email t@t; git config user.name t
mkdir -p .factory docs/specs src tests
printf 'paths:\n  specs: docs/specs/\n  tests: tests/\n  protected: [.github/, .factory/]\n' > .factory/project.yaml
git add -A; git commit -qm init; BASE=$(git rev-parse HEAD)
commit() { # role, file
  mkdir -p "$(dirname "$2")"; echo x >> "$2"; git add -A
  git commit -qm "change $2" -m "Factory-Role: $1"
}
guard() { BASE="$BASE" HEAD="$(git rev-parse HEAD)" bash "$TMP/guard.sh"; }
branch() { git checkout -q "$BASE" 2>/dev/null; git checkout -q -B "t$RANDOM"; }

# The PR that adds the profile has none on its base: the guard falls back to the defaults.
git checkout -q -b noprofile "$BASE"; git rm -rq .factory; git commit -qm "no profile"; NOPROF=$(git rev-parse HEAD)
commit dev src/x.js; mkdir -p .factory; printf 'paths: {}\n' > .factory/project.yaml; git add -A; git commit -qm "add profile"
check "PR adding the profile passes" "BASE=$NOPROF HEAD=\$(git rev-parse HEAD) bash '$TMP/guard.sh'"
commit dev tests/x.test.js
check "default lanes apply without a base profile" "! BASE=$NOPROF HEAD=\$(git rev-parse HEAD) bash '$TMP/guard.sh'"

branch; commit spec docs/specs/1-a.md; commit tests tests/a.test.js; commit dev src/a.js
check "allows each role in its lane" "guard"
branch; commit dev tests/a.test.js
check "blocks dev touching tests" "! guard"
branch; commit dev docs/specs/1-a.md
check "blocks dev touching specs (custom folder)" "! guard"
branch; commit dev .github/workflows/ci.yml
check "blocks dev touching a protected path" "! guard"
branch; commit tests src/a.js
check "blocks tests touching code" "! guard"
branch; commit spec specs/1-a.md
check "blocks spec outside the configured folder" "! guard"
branch; mkdir -p src; echo y >> src/b.js; git add -A; git commit -qm "human change"
check "ignores commits without a role" "guard"
check "allows a roleless code commit on a squad branch" "REF=factory/1-a guard"
plain() { mkdir -p "$(dirname "$1")"; echo y >> "$1"; git add -A; git commit -qm "change $1" ${2:+-m "Factory-Role: $2"}; }
branch; plain tests/a.test.js
check "ignores a roleless tests commit on your own branch" "REF=fix/typo guard"
check "blocks a roleless tests commit on a squad branch" "! REF=factory/1-a guard"
branch; plain docs/specs/1-a.md
check "blocks a roleless spec commit on a squad branch" "! REF=factory/1-a guard"
branch; plain .github/workflows/ci.yml
check "blocks a roleless protected commit on a squad branch" "! REF=factory/1-a guard"
branch; plain tests/a.test.js qa
check "blocks an unknown role touching tests on a squad branch" "! REF=factory/1-a guard"
branch; commit spec docs/specs/1-a.md; commit tests tests/a.test.js; commit dev src/a.js
check "allows each role in its lane on a squad branch" "REF=factory/1-a guard"
# The base branch moved on (your own commit to the tests), and the squad branch caught up with it.
git checkout -q -B moved "$BASE"; plain tests/yours.test.js; MOVED=$(git rev-parse HEAD)
git update-ref refs/remotes/origin/main "$MOVED"
branch; commit dev src/a.js; git merge -q --no-edit "$MOVED"
check "ignores base-branch commits merged into a squad branch" "REF=factory/1-a BASE_REF=main guard"
commit dev tests/a.test.js
check "still blocks dev touching tests after catching up" "! REF=factory/1-a BASE_REF=main guard"
git update-ref -d refs/remotes/origin/main
cd "$KIT"

echo
if [ "$fail" -eq 0 ]; then echo "All $pass checks passed."; else echo "$fail of $((pass + fail)) checks failed."; exit 1; fi
