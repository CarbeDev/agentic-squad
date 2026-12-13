// The docs live in the repo's docs/ folder (the bots' pages in docs/bots/) and link to the kit's
// files with relative paths, which GitHub resolves. On the site, a link to another doc becomes a
// docs page, a bot's avatar and a picture (docs/img/*.webp) are served by the site, a link to
// any other file of the repo points to it on GitHub, and a diagram (docs/img/*.svg) is inlined so
// it uses the site's font.
// Links written in HTML (the squad's table) get the same treatment.
import { readFileSync } from 'node:fs';
import { dirname, relative, resolve, sep } from 'node:path';
import { visit } from 'unist-util-visit';

const ABSOLUTE = /^([a-z]+:|#|\/)/i;

export function relativeLinksToGitHub({ repoUrl, branch = 'main', base = '/' }) {
  const site = base.endsWith('/') ? base : `${base}/`;
  return (tree, file) => {
    const path = String(file.path ?? '');
    const at = path.lastIndexOf(`${sep}docs${sep}`);
    if (at < 0) return;
    const root = path.slice(0, at);
    const dir = dirname(path);

    // a path relative to this file -> its place on the site, or on GitHub
    const target = (url) => {
      const [p, hash = ''] = url.split('#');
      const anchor = hash ? `#${hash}` : '';
      const rel = relative(root, resolve(dir, p)).split(sep).join('/');
      const doc = rel.match(/^docs\/((?:bots\/)?[\w-]+)\.md$/);
      if (doc) return `${site}docs/${doc[1]}/${anchor}`;
      const avatar = rel.match(/^squad\/bots\/([\w-]+)\/avatar\.png$/);
      if (avatar) return `${site}img/avatars/${avatar[1]}.png`;
      const picture = rel.match(/^docs\/img\/([\w-]+)\.webp$/);
      if (picture) return `${site}img/docs/${picture[1]}.webp`;
      const last = rel.split('/').pop() ?? '';
      const kind = p.endsWith('/') || !last.includes('.') ? 'tree' : 'blob';
      return `${repoUrl}/${kind}/${branch}/${rel}${anchor}`;
    };

    visit(tree, 'paragraph', (node, index, parent) => {
      const [img] = node.children;
      if (node.children.length !== 1 || img.type !== 'image' || !/^[\w./-]+\.svg$/.test(img.url)) return;
      const svg = readFileSync(resolve(dir, img.url), 'utf8').replace(/<\?xml[^>]*>\s*/, '');
      parent.children[index] = { type: 'html', value: `<figure class="diagram">${svg}</figure>` };
    });

    visit(tree, ['link', 'image'], (node) => {
      if (!ABSOLUTE.test(node.url)) node.url = target(node.url);
    });

    visit(tree, 'html', (node) => {
      node.value = node.value.replace(/\b(href|src)="([^"]+)"/g,
        (all, attr, url) => (ABSOLUTE.test(url) ? all : `${attr}="${target(url)}"`));
    });
  };
}
