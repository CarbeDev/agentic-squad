// @ts-check
import { defineConfig } from 'astro/config';
import { relativeLinksToGitHub } from './src/lib/remark-repo-links.mjs';
import { REPO_URL } from './src/data/site.mjs';

// GitHub Pages serves the site under /<repo>/: set SITE_BASE=/ for a custom domain.
export default defineConfig({
  site: process.env.SITE_URL ?? 'https://yoanbernabeu.github.io',
  base: process.env.SITE_BASE ?? '/agentic-squad',
  trailingSlash: 'always',
  markdown: {
    remarkPlugins: [[relativeLinksToGitHub, { repoUrl: REPO_URL }]],
    shikiConfig: { theme: 'github-dark-dimmed' },
  },
});
