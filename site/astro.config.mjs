// @ts-check
import { defineConfig } from 'astro/config';
import { relativeLinksToGitHub } from './src/lib/remark-repo-links.mjs';
import { REPO_URL } from './src/data/site.mjs';

// Served at https://agentic-squad.yoandev.co, by Netlify (see netlify.toml at the repo root).
// To serve it elsewhere, set SITE_URL, and SITE_BASE if it lives under a path.
export default defineConfig({
  site: process.env.SITE_URL ?? 'https://agentic-squad.yoandev.co',
  base: process.env.SITE_BASE ?? '/',
  trailingSlash: 'always',
  markdown: {
    remarkPlugins: [[relativeLinksToGitHub, { repoUrl: REPO_URL, base: process.env.SITE_BASE ?? '/' }]],
    shikiConfig: { theme: 'github-dark-dimmed' },
  },
});
