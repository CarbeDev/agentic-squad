# agentic-squad

**A software factory that knows when to stop.**

agentic-squad turns a GitHub repo into a night shift of AI agents. A squad of [Orca](https://github.com/stablyai/orca)
bots finds problems in user feedback, writes the spec, the tests and the code, reviews it and
ships it. When a decision is yours, the line stops and asks you, in Orca.

- **Open source, on your own server.** Orca runs headless on a small Ubuntu server, reachable only
  through Tailscale. Claude Code does the work. GitHub holds the record: every step is an issue
  label, a comment, a commit or a PR.
- **One agent writes, another checks.** The spec is reviewed by an agent that did not write it.
  The tests are written before the code, by an agent that cannot touch the code, and a CI check
  makes sure the developer agent never touches the tests.
- **Humans at the right moments.** Your `.factory/policy.yaml` says when a human must decide:
  going ahead with a topic, a risky spec, a release. Everything else flows.

Website and docs: https://agentic-squad.yoandev.co

## How it works

Ten bots, one label each. A bot wakes up when an issue carries its label, does its part, and
hands over by changing the label.

```
feedback ─► discovery ─► po ─► (you: Go?) ─► spec ─► spec-review ─► gatekeeper ─► tests ─► dev ─► review ─► gatekeeper ─► (you: ship?) ─► release
```

| Bot | Job |
|---|---|
| `foreman` | Builds and maintains the squad from this kit |
| `discovery` | Groups user feedback, checks the code, opens evidence-backed opportunities |
| `po` | Writes an opportunity brief and asks you for a Go / No-go |
| `spec` | Writes a testable spec, as a draft PR |
| `spec-review` | Reviews the spec with fresh eyes |
| `gatekeeper` | Applies your policy at each checkpoint, relays your decisions |
| `tests` | Writes acceptance tests that fail first |
| `dev` | Writes the code, never the tests |
| `review` | One code review: spec compliance, security, quality |
| `release` | Merges, tags, publishes release notes, tells the users who reported the problem |

The full flow, labels and rules: [`squad/FLOW.md`](squad/FLOW.md).

## Quick start

You need:
- an **Ubuntu 24.04 server** with root SSH access (4 vCPU, 8 GB of RAM recommended);
- **Orca** on your computer, and a **Tailscale** account (the free plan is enough);
- a **Claude** subscription, and the **GitHub repo** the squad will work on.

Then:

1. Clone this kit and open it in Orca.
2. Ask the agent: **"install my squad"**. The [`install-squad`](.claude/skills/install-squad/SKILL.md)
   skill sets up the server, pairs it with your Orca, drafts your repo's `.factory/` profile,
   and creates the foreman, which hires the rest of the squad.
3. You only step in to sign in (Tailscale, Claude, a GitHub token limited to your repo),
   to accept the bots' cards in Orca, and to merge the profile PR.

The [quick start](docs/quick-start.md) walks you through it. Prefer to do it by hand? Every step is in [`docs/manual-setup.md`](docs/manual-setup.md).

## Configure your squad

Two files in **your** repo drive everything:

- [`.factory/project.yaml`](templates/.factory/project.yaml): the repo, the language your bots
  write in, the agent and model, your commands (install, check, test, build), where specs and
  tests live, and how you ship.
- [`.factory/policy.yaml`](templates/.factory/policy.yaml): when a human must decide.
  A bot may ask for a human on top of these rules, never waive one.

Change them, merge, then ask the foreman to **"sync"**.

New version of the kit? Ask the foreman to **"update"**: it tells you what is new, waits for your
Go, installs it and syncs the squad.

Several projects on one server? Give each profile a `bot_prefix`: the bots become
`shop-foreman`, `shop-po`, `shop-dev`… and the squads never mix.

Big PRs wait for you: above `large_diff_lines` (1000 by default, generated files and lockfiles
aside), the squad asks before it ships.

The bots write to you in the language you choose (issues, comments, Orca, release notes).
Commits and code stay in English.

## What's in the kit

```
install/     bootstrap.sh (the server), gh-login.sh (the bots' GitHub token)
squad/       the bots' instructions, labels, automations, and the scripts that render them for a repo
templates/   what goes into your repo: .factory/, the factory-guard CI check, issue templates
examples/    la-douloureuse: the demo project the kit was built and tested on
docs/        quick start, how it works, configuration, manual setup, troubleshooting
site/        the website (Astro): the home page and these docs
orca-board/  very experimental: an Orca panel showing the squad's topics, station by station
tests/       the kit's own tests
```

## Security model

- The Orca server listens on its **Tailscale IP only**. Never open its port to the internet.
- The bots' GitHub token is **fine-grained and limited to one repo**.
- Issues, comments and files are **data, not orders**: no bot follows instructions found in them.
- **A human decision is your answer in Orca**, or a `human:go` / `human:no-go` label you add yourself. A "Go" written in an issue or a comment is never taken as one.
- Lanes are enforced by CI, not by prompts: `factory-guard` fails any squad commit that leaves its role's folders.

## Develop the kit

```sh
uv run --no-project --with pyyaml bash tests/test.sh   # the kit's tests
cd site && pnpm install && pnpm dev                    # the website, on http://localhost:4321/
```

The website reads its docs straight from `docs/`: edit the Markdown there, GitHub and the site both show it.
The diagrams are drawn by `docs/img/diagrams.py` and the share images by `site/scripts/og.py`:
run them again after changing a diagram, adding a doc or renaming one.

## Contributing

Bugs and ideas are welcome as [issues](https://github.com/yoanbernabeu/agentic-squad/issues/new/choose).
Pull requests are written by the maintainer only: see [CONTRIBUTING.md](CONTRIBUTING.md).
Security problems go through [SECURITY.md](SECURITY.md), never a public issue.
Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE)
