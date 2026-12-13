# Changelog

Notable changes to agentic-squad. The kit follows [semantic versioning](https://semver.org/)
from its first release.

## Unreleased

### Added
- The kit: ten bots (foreman, discovery, po, spec, spec-review, gatekeeper, tests, dev, review,
  release), their scheduled automations and labels, rendered for any repo from a
  `.factory/project.yaml` profile and a `.factory/policy.yaml` policy.
- The `install-squad` skill: the whole install from Orca, with the user only signing in.
- `install/bootstrap.sh`: an Ubuntu 24.04 server running Orca headless behind Tailscale.
- The `factory-guard` CI check: each bot stays in its lane.
- Bot name prefixes, for several squads on one server (`bot_prefix`).
- A configurable size above which a PR waits for a human (`large_diff_lines`, 1000 by default).
- The website and docs, at https://agentic-squad.yoandev.co.
