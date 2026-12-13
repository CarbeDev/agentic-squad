// llms.txt (https://llmstxt.org): what the project is, and where its docs are, for AI assistants.
import type { APIRoute } from 'astro';
import { getDocs } from '../lib/docs';
import { SITE_NAME, TAGLINE, DESCRIPTION, REPO_URL } from '../data/site.mjs';

export const GET: APIRoute = async ({ site }) => {
  const base = import.meta.env.BASE_URL;
  const url = (p: string) => new URL(`${base}${p}`, site).href;
  const docs = await getDocs();
  const groups = [...new Set(docs.map((d) => d.group))];
  const text = [
    `# ${SITE_NAME}`,
    '',
    `> ${TAGLINE}. ${DESCRIPTION}`,
    '',
    `Source code (MIT): ${REPO_URL}`,
    `Full docs in one file: ${url('llms-full.txt')}`,
    '',
    ...groups.flatMap((g) => [
      `## ${({ Start: 'Getting started', Squad: 'The bots' } as Record<string, string>)[g] ?? 'Using the kit'}`,
      '',
      ...docs.filter((d) => d.group === g).map((d) => `- [${d.title}](${url(`docs/${d.slug}.md`)}): ${d.description}`),
      '',
    ]),
  ].join('\n');
  return new Response(text, { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
};
