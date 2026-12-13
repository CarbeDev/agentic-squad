// The docs live in the repo's docs/ folder and link to the kit's files with relative paths,
// which GitHub resolves. On the site, a link to another doc becomes a docs page, a link to any
// other file of the repo points to it on GitHub, and a diagram (docs/img/*.svg) is inlined so
// it uses the site's font.
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { visit } from 'unist-util-visit';

export function relativeLinksToGitHub({ repoUrl, branch = 'main' }) {
  return (tree, file) => {
    const path = String(file.path ?? '');
    if (!path.includes('/docs/')) return;

    visit(tree, 'paragraph', (node, index, parent) => {
      const [img] = node.children;
      if (node.children.length !== 1 || img.type !== 'image' || !/^[\w./-]+\.svg$/.test(img.url)) return;
      const svg = readFileSync(resolve(dirname(path), img.url), 'utf8').replace(/<\?xml[^>]*>\s*/, '');
      parent.children[index] = { type: 'html', value: `<figure class="diagram">${svg}</figure>` };
    });

    visit(tree, 'link', (node) => {
      const url = node.url;
      if (/^([a-z]+:|#|\/)/i.test(url)) return;
      const [p, hash = ''] = url.split('#');
      const anchor = hash ? `#${hash}` : '';
      const doc = p.match(/^(?:\.\/)?([\w-]+)\.md$/);
      if (doc) { node.url = `../${doc[1]}/${anchor}`; return; }
      const clean = p.replace(/^\.\.\//, '').replace(/^\.\//, '');
      const kind = clean.endsWith('/') || !clean.includes('.') ? 'tree' : 'blob';
      node.url = `${repoUrl}/${kind}/${branch}/${clean}${anchor}`;
    });
  };
}
