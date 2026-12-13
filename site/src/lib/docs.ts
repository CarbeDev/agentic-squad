// The docs, read once from the repo's docs/ folder, in the reading order of DOCS.
// Title: the first H1. Description: the first paragraph, as plain text.
import { getCollection, type CollectionEntry } from 'astro:content';
import { DOCS } from '../data/site.mjs';

export interface Doc {
  slug: string; title: string; description: string; group: string; body: string;
  parent?: string; bot?: string;
  entry: CollectionEntry<'docs'>;
}

const plain = (md: string) => md
  .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
  .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
  .replace(/[`*_]/g, '')
  .replace(/\s+/g, ' ')
  .trim();

// Whole sentences, up to about 160 characters, for search results.
const short = (text: string) => {
  let out = '';
  for (const s of text.match(/[^.!?]+[.!?]+/g) ?? [text]) {
    if (out && (out + s).length > 160) break;
    out += s;
  }
  return out.trim();
};

export async function getDocs(): Promise<Doc[]> {
  const entries = await getCollection('docs');
  const byId = new Map(entries.map((e) => [e.id, e]));
  const missing = DOCS.filter((d) => !byId.has(d.slug)).map((d) => d.slug);
  const unlisted = entries.filter((e) => !DOCS.some((d) => d.slug === e.id)).map((e) => e.id);
  if (missing.length || unlisted.length) throw new Error(`docs: missing ${missing} / not in DOCS: ${unlisted}`);
  return DOCS.map((d) => {
    const entry = byId.get(d.slug)!;
    const body = entry.body ?? '';
    const title = body.match(/^#\s+(.+)$/m)?.[1].trim() ?? d.title;
    const afterTitle = body.split(/^#\s+.+$/m)[1] ?? '';
    const first = afterTitle.split(/\n\s*\n/).map((p) => p.trim()).find((p) => p && !/^[#!|`><-]/.test(p)) ?? '';
    return { slug: d.slug, title, description: short(plain(first)), group: d.group, parent: d.parent, bot: d.bot, body, entry };
  });
}
