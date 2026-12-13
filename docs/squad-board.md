# Squad board

A panel in Orca that shows where each topic stands, which bot has it, and what waits for you.
**Very experimental:** it may break with any release of Orca or of the kit, and it is not part of
the install.

<p align="center"><img src="img/squad-board.webp" width="380" alt="The squad board in Orca: a topic waiting for you on top, with the bot that asked and its question, then the line of numbered stations, with a topic at dev and one at review, each carried by its bot"></p>

## What it shows

**Waiting for you.** Each topic the squad stopped on, as a lit sheet: the bot that asked, its
question, the policy rule behind it, how long it has waited, and where to answer (that bot in
Orca, under "Needs you", or the `human:go` and `human:no-go` labels on GitHub).

**The line.** One numbered station per step, from intake to release. Each topic is a box carried
by the bot whose turn it is, and the bot's light is on while it works on it. A box shows:

- how long the topic has been at this station;
- its pull request: draft or ready, the checks, the size of the change;
- the review round, from the second one on;
- the last step a bot wrote on the issue.

**Shipped this week.** The topics released in the last seven days, with their version.

It reads the repo every minute, and at once with the refresh button. Widen the panel and the line
runs from left to right.

## Install it

You need the GitHub CLI on your computer, signed in with an account that can see the repo
(`gh auth login`). The board reads the repo with it, on your computer: it does not use the bots'
token, and it changes nothing on GitHub.

From your clone of the kit:

```sh
orca plugin install "$PWD/orca-board"
```

Orca lists what the plugin may do (run its own code on your computer, keep the repo name in its
storage) and prints the same command with `--approve <fingerprint>`: run it to install.

Then open **Squad board (experimental)** in Orca's right sidebar, and type the repo your squad
works on, as `owner/name`.

To get a newer version, update your clone of the kit, then:

```sh
orca plugin update local.squad-board
```

On another computer, clone the kit there first: the plugin is installed from the folder.

## What it cannot do

- **Open the bot's conversation.** An Orca plugin cannot open a bot or the "Needs you" list, so the
  sheet tells you which bot to answer.
- **Read a topic whose step labels were renamed.** It knows the labels of
  [the flow](how-it-works.md#the-flow), as the kit creates them.
- **Follow several repos at once.** One repo per panel; "Follow another repo" switches.

## Its code

[`orca-board/`](../orca-board/README.md): the panel, its worker and their tests.
