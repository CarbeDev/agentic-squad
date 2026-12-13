// The docs' pictures (docs/img/*.webp), served straight from the repo's docs/ folder: one source,
// shown by GitHub and by the site. The diagrams (docs/img/*.svg) are inlined instead.
import type { APIRoute } from 'astro';
import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

// the site is built from site/: the docs are one level up
const IMG = resolve(process.cwd(), '../docs/img');

export function getStaticPaths() {
  return readdirSync(IMG)
    .filter((f) => f.endsWith('.webp'))
    .map((f) => ({ params: { name: f.slice(0, -'.webp'.length) } }));
}

export const GET: APIRoute = ({ params }) =>
  new Response(readFileSync(resolve(IMG, `${params.name}.webp`)), { headers: { 'Content-Type': 'image/webp' } });
