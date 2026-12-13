# Example: La Douloureuse

The squad that maintains [La Douloureuse](https://github.com/yoanbernabeu/la-douloureuse), a small
bill splitter. It is the demo used to build and test agentic-squad.

- [`.factory/project.yaml`](.factory/project.yaml): a static Astro app, pnpm, Vitest, GitHub Pages, bots writing in French.
- [`.factory/policy.yaml`](.factory/policy.yaml): the default policy, with a rule for the bills saved in localStorage.

A first scenario ran end to end: four user reports about a lost cent, triaged into one topic,
specified, tested, fixed, reviewed and released as v1.0.1 in 49 minutes, with three human
decisions, all taken in Orca.
