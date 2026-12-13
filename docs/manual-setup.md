# Manual setup

Every step the `install-squad` skill runs, in order, for those who prefer to do it by hand.

In the tables, 🤖 is a command to run and ✋ is you, in a browser or in Orca.

Placeholders: `<host>` your server (`root@1.2.3.4`), `<port>` its SSH port, `<name>` the server's
name in Orca and Tailscale (`agentic-squad`), `<repo>` your repo (`owner/name`), `<repo-name>` its name.

## 1. Your computer

| # | | Step |
|---|---|---|
| 1.1 | ✋ | Install [Tailscale](https://tailscale.com/download) and log in. |
| 1.2 | ✋ | Install [Orca](https://github.com/stablyai/orca), ideally the version pinned in `install/bootstrap.sh`. |

## 2. Your repo's profile

| # | | Step |
|---|---|---|
| 2.1 | 🤖 | Copy `templates/.factory/` to the root of your repo and fill in `project.yaml`. Edit `policy.yaml` if you like. |
| 2.2 | 🤖 | Copy `templates/.github/workflows/factory-guard.yml` and `templates/.github/ISSUE_TEMPLATE/` into your repo's `.github/`. |
| 2.3 | 🤖 | Check the profile renders: `uv run --no-project --with pyyaml python3 squad/render.py --project <your-clone> --out /tmp/squad`. |
| 2.4 | ✋ | Commit and merge to the default branch. The squad reads `.factory/` from there. |

## 3. The server

| # | | Step |
|---|---|---|
| 3.1 | 🤖 | `scp -P <port> install/bootstrap.sh install/gh-login.sh <host>:` (side by side: the bootstrap installs `gh-login.sh` into `/home/orca`). |
| 3.2 | 🤖 | `ssh -t -p <port> <host> 'TS_HOSTNAME=<name> NODE_MAJOR=24 bash bootstrap.sh'` (drop `NODE_MAJOR` if your project doesn't use Node; add `EXTRA_APT="..."` for other tools). |
| 3.3 | ✋ | The script stops on a `https://login.tailscale.com/...` link: open it and approve the machine. To skip this, pass `TS_AUTHKEY=tskey-...`. |
| 3.4 | 🤖 | Run the same command again. It installs the Orca service, bound to the Tailscale IP only, and prints that IP. |

## 4. Pair your Orca with the server

| # | | Step |
|---|---|---|
| 4.1 | 🤖 | On the server: `sudo -iu orca orca-ide pair --address <tailscale-ip> --json` prints an `orca://pair?...` link. **Keep it secret.** |
| 4.2 | 🤖 | On your computer: `orca environment add --name <name> --pairing-code '<link>'`, then `orca status --environment <name>`. The link can also be pasted in Orca: Settings → Remote Orca Servers → Add server. |

## 5. Accounts

| # | | Step |
|---|---|---|
| 5.1 | ✋ | Claude: `ssh -t -p <port> <host> 'sudo -iu orca orca-ide account add --agent claude'`, then sign in in your browser. |
| 5.2 | 🤖 | **Select** that account: `sudo -iu orca orca-ide account list --agent claude`, then `sudo -iu orca orca-ide account select --agent claude --account <id>`. Without it, bots fail with "Claude isn't signed in". |
| 5.3 | ✋ | GitHub: create a [fine-grained token](https://github.com/settings/personal-access-tokens/new) with access to **your repo only**, and permissions Contents, Issues, Pull requests: *Read and write*, Actions: *Read*. |
| 5.4 | ✋ | `ssh -t -p <port> <host> 'sudo -iu orca bash ~/gh-login.sh <repo>'` and paste the token. It is never displayed and never leaves the server. |

## 6. The kit and the repo on the server

| # | | Step |
|---|---|---|
| 6.1 | 🤖 | From the kit: `git archive --format=tar HEAD \| ssh -p <port> <host> 'mkdir -p /home/orca/agentic-squad && tar -x -C /home/orca/agentic-squad && chown -R orca:orca /home/orca/agentic-squad'` |
| 6.2 | 🤖 | `sudo -iu orca bash -lc 'mkdir -p ~/projects && git clone https://github.com/<repo>.git ~/projects/<repo-name> && orca-ide repo add --path ~/projects/<repo-name>'` |
| 6.3 | 🤖 | `sudo -iu orca /home/orca/agentic-squad/squad/render.sh /home/orca/projects/<repo-name>`: renders the squad into `~/.squad/` and prints the foreman's name (`foreman`, or `<bot_prefix>-foreman`). |

## 7. The squad

| # | | Step |
|---|---|---|
| 7.1 | ✋ | In Orca: Bots → + → New bot, named as the foreman's name from 6.3, computer **`<name>`**, agent Claude → Create. |
| 7.2 | 🤖 | `sudo -iu orca /home/orca/agentic-squad/squad/apply.sh`: installs the foreman's instructions and the labels. Exit code 2 and "bots to create first" are expected here. |
| 7.3 | ✋ | Tell the foreman "build the squad", in its chat or with `orca orchestration send --on <name> --to bot:<foreman-name> --type handoff --subject "Build the squad" --body "Build the squad, as your SOUL.md says."` |
| 7.4 | ✋ | Accept the 9 "Create bot" cards. The foreman then installs every bot's instructions and creates the automations, and reports. |

## 8. First run

Open an issue with the **New topic** template. Within a few minutes the PO bot picks it up and
asks you for a Go / No-go in Orca.
