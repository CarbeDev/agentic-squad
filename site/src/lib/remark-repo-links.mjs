// The docs live in the repo's docs/ folder and link to the kit's files with relative paths,
// which GitHub resolves. On the site, a link to another doc becomes a docs page, and a link
// to any other file of the repo points to it on GitHub.
import { visit } from 'unist-util-visit';

export function relativeLinksToGitHub({ repoUrl, branch = 'main' }) {
  return (tree, file) => {
    const fromDocs = String(file.path ?? '').includes('/docs/');
    if (!fromDocs) return;
    visit(tree, 'link', (node) => {
      const url = node.url;
      if (/^([a-z]+:|#|\/)/i.test(url)) return;
      const [path, hash = ''] = url.split('#');
      const anchor = hash ? `#${hash}` : '';
      const doc = path.match(/^(?:\.\/)?([\w-]+)\.md$/);
      if (doc) { node.url = `../${doc[1]}/${anchor}`; return; }
      const clean = path.replace(/^\.\.\//, '').replace(/^\.\//, '');
      const kind = clean.endsWith('/') || !clean.includes('.') ? 'tree' : 'blob';
      node.url = `${repoUrl}/${kind}/${branch}/${clean}${anchor}`;
    });
  };
}
