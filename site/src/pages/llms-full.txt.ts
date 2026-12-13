// Every doc, in reading order, in one Markdown file, for AI assistants.
import type { APIRoute } from 'astro';
import { getDocs } from '../lib/docs';
import { SITE_NAME, TAGLINE, DESCRIPTION, REPO_URL } from '../data/site.mjs';

export const GET: APIRoute = async () => {
  const docs = await getDocs();
  const text = [`# ${SITE_NAME}`, '', `> ${TAGLINE}. ${DESCRIPTION}`, '', `Source code (MIT): ${REPO_URL}`, '',
    // each doc's headings go one level down, under the file's own title
    ...docs.map((d) => d.body.trim().replace(/^(#{1,5}) /gm, '#$1 '))]
    .join('\n\n');
  return new Response(text, { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
};
