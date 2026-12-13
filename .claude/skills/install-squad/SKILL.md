---
name: install-squad
description: Set up an agentic squad end to end from this kit - an Ubuntu server running Orca headless behind Tailscale, a team of Orca bots working on one GitHub repo, and the repo's .factory/ profile. Use when the user asks to install, set up, deploy or resume their squad, or to add the squad to a repo.
---

# Install a squad

You are running inside Orca, on the user's computer, in a clone of the agentic-squad kit.
You set the squad up **with** the user: you run every scripted step, and you stop for the
steps only they can do (a login in a browser, a token, a click in Orca). Follow the steps in
order. Every step is idempotent: when resuming, check what is already done and skip it.

Keep a checklist (a todo list) of the 8 steps below and update it as you go.

## Ground rules

- **Never print, log or paste a secret**: GitHub tokens, Tailscale auth keys, Claude logins, Orca
  pairing links (`orca://pair?...`). Secrets are typed by the user in a terminal you open for
  them, or passed from one command to the next inside a single shell pipeline.
- **Ask before any write outside this machine and the server**: commits or PRs on the user's
  repo, issues, repository settings. Show what you will do, then wait for a yes.
- Interactive steps run in a terminal you open with
  `orca terminal create --title "<what>" --command "<cmd>" --focus`: the user types there,
  you watch with `orca terminal read` / `orca terminal wait`.
- Write to the user in their language. The kit, the commits and the files stay in English.
- If a step fails, read the error, fix the cause, and re-run only that step. Never work around
  a check (checksum, guard, permission).

## 1. Gather the inputs

Ask in one message, with defaults:
- the server: `user@host` and SSH port of an **Ubuntu 24.04** server they can reach as root
  (4 vCPU and 8 GB of RAM recommended; agents running in parallel need the memory);
- the GitHub repo the squad will work on (`owner/name`);
- the name of the server in Orca and in their tailnet (default `agentic-squad`);
- whether this server will host other squads later. If so, set `bot_prefix` in the profile
  (step 2): the bots become `<prefix>-foreman`, `<prefix>-po`... and never clash between projects.

Then check the client side yourself and report:
- `orca --version`: the Orca app must be the version pinned in `install/bootstrap.sh`
  (`ORCA_VERSION`). Older clients usually pair, but recommend the same version.
- `tailscale status`: Tailscale must be installed and logged in on this computer. If not,
  stop and point the user to https://tailscale.com/download.
- `ssh -p <port> -o BatchMode=yes <user@host> true`: SSH works with a key.
- `gh auth status`: only needed on this computer for step 2 (reading the repo).

## 2. The repo's profile (`.factory/`)

Check whether the repo already has `.factory/project.yaml` (`gh api repos/<repo>/contents/.factory/project.yaml`).

If not, draft it:
1. Clone the repo into a temporary folder and read it: README, package manager and lockfile,
   scripts (test, lint, typecheck, build), test framework and test folder, CI workflows,
   deploy workflow, default branch, the language of its issues.
2. Fill `templates/.factory/project.yaml` from what you found. Ask the user only what the code
   cannot tell: `owner` (how the bots address them), `language` (the language the bots write
   in), `timezone`, `bot_prefix` (see step 1), and a short `context` paragraph if the README is thin.
   Ask in the same message, with its default, for `large_diff_lines`: the PR size (in lines,
   generated files and lockfiles aside) above which the squad waits for them before release.
   1000 by default; leave the field out if they keep the default.
3. Copy `templates/.factory/policy.yaml` as is: tell the user it is theirs to edit.
4. Add `templates/.github/workflows/factory-guard.yml` and the two issue templates
   (`templates/.github/ISSUE_TEMPLATE/`). If `support_label` is not `support`, update the
   feedback template's label.
5. Show the files, then **ask** whether to open a PR on their repo with them
   (`chore: add agentic-squad profile`). The squad reads `.factory/` from the default branch,
   so the PR must be merged before step 6. The user merges it.

Validate the profile before moving on: `python3 squad/render.py --project <clone> --out <tmp>`
must succeed (it needs PyYAML; `uv run --no-project --with pyyaml python3 ...` works too).

## 3. The server

Copy both scripts side by side (the bootstrap installs `gh-login.sh` into the `orca` user's
home for step 5), then open a terminal for the bootstrap, because the first run prints a
Tailscale login link the user must open:

```sh
scp -P <port> install/bootstrap.sh install/gh-login.sh <user@host>:
orca terminal create --title "Server bootstrap" --focus \
  --command "ssh -t -p <port> <user@host> 'TS_HOSTNAME=<name> NODE_MAJOR=<toolchain.node or empty> SQUAD_MODEL=<model> bash bootstrap.sh'"
```

Tell the user to open the link and approve the machine in Tailscale. When they confirm, run
the same command again yourself (no terminal needed): it installs the Orca service and prints
the server's Tailscale IP. Check `ssh ... 'sudo -iu orca orca-ide status'`.

`orca-ide status` reporting "Browser automation has no backend" is expected on a server.

## 4. Pair this Orca with the server

The pairing link is a secret: keep it inside one pipeline.

```sh
link=$(ssh -p <port> <user@host> "sudo -iu orca orca-ide pair --address <tailscale-ip> --json" | grep -o 'orca://pair[^"]*' | head -n1) \
  && orca environment add --name <name> --pairing-code "$link"; unset link
orca status --environment <name>
```

## 5. The accounts (the user types, you watch)

**Claude.** Open a terminal:
`ssh -t -p <port> <user@host> 'sudo -iu orca orca-ide account add --agent claude'`.
The user signs in in their browser. Then select that account yourself, or the bots will fail
with "Claude isn't signed in": `sudo -iu orca orca-ide account list --agent claude` to find it,
then `sudo -iu orca orca-ide account select --agent claude --account <id>`.

**GitHub.** The bots act with a **fine-grained token limited to the one repo**. Ask the user to
create it at https://github.com/settings/personal-access-tokens/new with:
- Repository access: *Only select repositories* → the repo;
- Permissions: Contents, Issues, Pull requests: *Read and write*; Actions: *Read*;
- an expiry date that suits them.

Then open a terminal: `ssh -t -p <port> <user@host> 'sudo -iu orca bash ~/gh-login.sh <repo>'`.
The token is typed there, never shown. Check with `ssh ... 'sudo -iu orca gh auth status'`.

## 6. The kit and the repo on the server

Ship the kit as committed (no local junk), clone the repo, register it in Orca and render:

```sh
git archive --format=tar HEAD | ssh -p <port> <user@host> \
  'rm -rf /home/orca/agentic-squad && mkdir -p /home/orca/agentic-squad && tar -x -C /home/orca/agentic-squad && chown -R orca:orca /home/orca/agentic-squad'
ssh -p <port> <user@host> "sudo -iu orca bash -lc 'mkdir -p ~/projects && { [ -d ~/projects/<repo-name> ] || git clone https://github.com/<repo>.git ~/projects/<repo-name>; } && orca-ide repo add --path ~/projects/<repo-name>'"
ssh -p <port> <user@host> "sudo -iu orca /home/orca/agentic-squad/squad/render.sh /home/orca/projects/<repo-name>"
```

The last command must print "Rendered 10 bots…" and the foreman's name: `foreman`, or
`<prefix>-foreman` with a `bot_prefix`. Use that name below. It fails if `.factory/project.yaml` is not on
the default branch yet: go back to step 2.

## 7. The foreman, then the squad

1. Ask the user to create the first bot in Orca: **Bots → + → New bot**, named exactly as the foreman's name from step 6,
   computer **`<name>`** (the server, not this computer), agent Claude → Create.
2. Install its instructions: `ssh ... "sudo -iu orca /home/orca/agentic-squad/squad/apply.sh"`.
   It installs the foreman's SOUL and creates the labels. It ends with "bots to create first:"
   and exit code 2: that is expected, the foreman creates them next.
3. Hand over:
   ```sh
   orca orchestration send --on <name> --to bot:<foreman-name> --type handoff \
     --subject "Build the squad" --body "Build the squad, as your SOUL.md says."
   ```
4. The foreman offers 9 "Create bot" cards in Orca: the user accepts each one. The foreman then
   installs every SOUL and creates the 10 automations, and reports a table. Wait for it
   (`orca orchestration check`) and relay the table.

## 8. First run

Check the automations exist: `ssh ... "sudo -iu orca orca-ide automations list"`.

Then **offer** (ask first) to open a first issue with the "New topic" template, about a small
real problem in their repo. Within 3 minutes the PO bot picks it up and asks the user for a
Go / No-go in Orca. That is the squad working.

End with a short summary: the server, the bots, where the human decides (Orca, "Needs you"),
how to change the rules (`.factory/policy.yaml`, then ask the foreman to "sync"), and the
docs in `docs/`.
