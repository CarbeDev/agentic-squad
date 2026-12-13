// The bots' avatars, served straight from the kit (squad/bots/<bot>/avatar.png): one source,
// used by Orca, by GitHub and by the docs.
import type { APIRoute } from 'astro';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { DOCS } from '../../../data/site.mjs';

// the site is built from site/: the kit's bots are one level up
const KIT = resolve(process.cwd(), '../squad/bots');

export function getStaticPaths() {
  return DOCS.filter((d) => d.bot).map((d) => ({ params: { bot: d.bot } }));
}

export const GET: APIRoute = ({ params }) =>
  new Response(readFileSync(resolve(KIT, `${params.bot}/avatar.png`)), { headers: { 'Content-Type': 'image/png' } });
