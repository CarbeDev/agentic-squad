# Security policy

agentic-squad installs software on a server, holds a GitHub token, and lets AI agents change
code. Security problems in it matter; thank you for reporting them privately.

## What to report

For example:
- a way for an issue, a comment or a file to make a bot act on instructions it should ignore
  (prompt injection) and do something outside its role;
- a way around the `factory-guard` check, the policy, or a human decision;
- a flaw in `install/bootstrap.sh` or `install/gh-login.sh`: an exposed service, a secret
  written to disk or to a log, a missing integrity check;
- a token or a pairing link that the kit prints or leaks.

Problems in Orca, Claude Code, Tailscale or GitHub themselves should go to those projects.

## How to report

Do not open a public issue. Use GitHub's private reporting: on the repository, open
**Security**, then **Report a vulnerability**. Describe the problem, how to reproduce it, and
its impact. You will get an answer within a week, and credit in the fix if you wish.

## Supported versions

Only the latest commit on `main` and the latest release are supported. Update before reporting.
