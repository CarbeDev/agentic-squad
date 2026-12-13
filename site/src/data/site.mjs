// One place for the project's public coordinates.
export const SITE_NAME = 'agentic-squad';
export const TAGLINE = 'A software factory that knows when to stop';
export const DESCRIPTION =
  'agentic-squad is an open source kit that turns a GitHub repo into a night shift of AI agents: ' +
  'they find the problems, write the spec, the tests and the code, and ship, and stop for a human ' +
  'when a decision is theirs. Built on Orca, Claude Code and Tailscale, on your own server.';
// For search results (about 160 characters at most).
export const SUMMARY =
  'An open source kit that turns your GitHub repo into a night shift of AI agents, ' +
  'with a human at the right moments. Built on Orca, Claude Code and Tailscale.';
export const AUTHOR = { name: 'YoanDev', url: 'https://yoandev.co' };
export const REPO_URL = 'https://github.com/yoanbernabeu/agentic-squad';
export const BRANCH = 'main';

// The docs, in reading order. Each entry is a file of the repo's docs/ folder (without .md);
// the bots' pages live in docs/bots/.
export const DOCS = [
  { slug: 'quick-start', title: 'Quick start', group: 'Start' },
  { slug: 'how-it-works', title: 'How it works', group: 'Start' },
  { slug: 'squad', title: 'The squad', group: 'Start' },
  // one page per bot, in the order of the line, under "The squad"
  ...['discovery', 'po', 'spec', 'spec-review', 'gatekeeper', 'tests', 'dev', 'review', 'release', 'foreman']
    .map((bot) => ({ slug: `bots/${bot}`, title: bot, group: 'Squad', parent: 'squad', bot })),
  { slug: 'configuration', title: 'Configuration', group: 'Use' },
  { slug: 'manual-setup', title: 'Manual setup', group: 'Use' },
  { slug: 'squad-board', title: 'Squad board', group: 'Use' },
  { slug: 'troubleshooting', title: 'Troubleshooting', group: 'Use' },
];
