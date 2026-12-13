import type { APIRoute } from 'astro';
import { getDocs } from '../lib/docs';

export const GET: APIRoute = async ({ site }) => {
  const base = import.meta.env.BASE_URL;
  const urls = ['', ...(await getDocs()).map((d) => `docs/${d.slug}/`)]
    .map((p) => `  <url><loc>${new URL(`${base}${p}`, site).href}</loc></url>`);
  const xml = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls.join('\n')}\n</urlset>\n`;
  return new Response(xml, { headers: { 'Content-Type': 'application/xml; charset=utf-8' } });
};
