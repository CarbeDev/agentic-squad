# Squad board

> **Very experimental.** A first try at following the squad from inside Orca. It may break with
> any Orca or kit release, its look and data will change, and it is not part of the install. Use
> it to try the idea, not to rely on it.

An Orca panel that shows what your agentic-squad is doing, without leaving Orca:

- **Waiting for you**: each topic the squad stopped on, with the bot that asked, its question and
  the policy rule behind it, and where to answer.
- **The line**: one station per step of the flow, from intake to release. Each topic is a box
  carried by the bot whose turn it is; the bot's light is on while it works on it. A box shows the
  linked PR (draft or ready, checks, size), the review rounds and the last step a bot wrote.
- **Shipped this week**: the topics released in the last seven days, with their version.

It refreshes every minute, and at once with the refresh button.

## How it works

The panel (`src/panel.html`, drawn by `src/view.ts`) asks the plugin's worker (`src/worker.ts`).
The worker reads the repo with **the GitHub CLI signed in on your computer** (`gh api graphql`), in
one small query a minute, and turns the answer into the board (`src/board.ts`). It only reads: it
never changes a label, a comment or an issue.

The worker runs on your computer, not on the squad's server: it does not use the bots' token.
`gh` must be installed and signed in (`gh auth login`) with an account that can see the repo.

## Install it

See [the docs page](../docs/squad-board.md#install-it). In short, from your clone of the kit:

```sh
orca plugin install "$PWD/orca-board"    # prints the access it asks for, and the --approve command
```

To work on it, load the folder instead: `orca plugin dev load ./orca-board`. Orca reloads it on
each save.

## Develop

```sh
orca plugin validate .
orca plugin test .                    # src/*.test.ts: the board, the view, the worker
npx -p typescript@5 tsc -p . --noEmit # types, after `orca plugin types .`
orca plugin shot local.squad-board --panel squad-board --width 420
```

The look follows the website: its night palette, the Archivo font (in `assets/fonts/`, under the
SIL Open Font License, `assets/fonts/OFL.txt`) and the bots' avatars (`assets/bots/`, made small
from `squad/bots/<bot>/avatar.png`).
