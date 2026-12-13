import { defineCollection } from 'astro:content';
import { glob } from 'astro/loaders';

// The docs are the plain Markdown files of the repo's docs/ folder: GitHub shows them as is,
// the site lays them out. No frontmatter: a page's title is its first heading.
const docs = defineCollection({
  loader: glob({ pattern: ['*.md', 'bots/*.md'], base: '../docs' }),
});

export const collections = { docs };
