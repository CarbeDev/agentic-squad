# Contributing

Thank you for wanting to help. agentic-squad is maintained by one person, so contributions
work a little differently from most projects: **everything starts with an issue, and pull
requests come from the maintainer only.**

## How to contribute

- **Found a bug?** [Open a bug report](https://github.com/yoanbernabeu/agentic-squad/issues/new?template=bug.yml).
  Say what you ran, what you expected, what happened, and your versions (Orca, Ubuntu, the kit's
  commit). Never paste a token, a pairing link or a login in an issue.
- **Have an idea?** [Open an idea](https://github.com/yoanbernabeu/agentic-squad/issues/new?template=idea.yml).
  Start from the problem you hit, not the solution: it helps find the right fix for everyone.
- **Found a security problem?** Do not open an issue. Follow [SECURITY.md](SECURITY.md).
- **A question about your own setup?** Read the [docs](https://agentic-squad.yoandev.co/docs/quick-start/)
  and the [troubleshooting page](docs/troubleshooting.md) first, then open a bug report if you are stuck.

## Pull requests

Pull requests from outside the project are closed automatically, with a link back here. It is
not about the quality of your work: the kit's instructions, guardrails and install steps have
to stay consistent with each other, and one maintainer can keep them so only by writing the
changes himself. A clear issue, with a reproduction or a proposal, is the most useful thing you
can send, and you will be credited in the fix.

## For the maintainer

```sh
uv run --no-project --with pyyaml bash tests/test.sh   # the kit's tests (needs yq)
python3 docs/img/diagrams.py                           # the docs' diagrams
cd site && pnpm install && pnpm dev                    # the website
cd site && uv run --no-project --with pillow --with fonttools --with brotli python3 scripts/og.py
                                                       # the share images
```

Commits follow `type: subject` (feat, fix, docs, refactor, test, chore), in English, in the
imperative, and reference the issue they close.
