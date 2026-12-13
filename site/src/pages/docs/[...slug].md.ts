// Each doc as plain Markdown, for AI assistants and anyone who wants the source.
import type { APIRoute } from 'astro';
import { getDocs } from '../../lib/docs';

export async function getStaticPaths() {
  return (await getDocs()).map((doc) => ({ params: { slug: doc.slug }, props: { body: doc.body } }));
}

export const GET: APIRoute = ({ props }) =>
  new Response(props.body, { headers: { 'Content-Type': 'text/markdown; charset=utf-8' } });
