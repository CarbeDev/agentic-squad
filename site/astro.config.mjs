// @ts-check
import { defineConfig } from 'astro/config';
import { relativeLinksToGitHub } from './src/lib/remark-repo-links.mjs';
import { REPO_URL } from './src/data/site.mjs';

// Served at https://agentic-squad.yoandev.co (public/CNAME). To serve it elsewhere, under
// a path, set SITE_URL and SITE_BASE, e.g. SITE_BASE=/agentic-squad for <user>.github.io.
export default defineConfig({
  site: process.env.SITE_URL ?? 'https://agentic-squad.yoandev.co',
  base: process.env.SITE_BASE ?? '/',
  trailingSlash: 'always',
  markdown: {
    remarkPlugins: [[relativeLinksToGitHub, { repoUrl: REPO_URL }]],
    shikiConfig: { theme: 'github-dark-dimmed' },
  },
});
