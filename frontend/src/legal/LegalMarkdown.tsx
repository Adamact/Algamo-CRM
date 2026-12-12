import Markdown, { type Components } from 'react-markdown';
import { Link } from 'react-router';
import remarkGfm from 'remark-gfm';

import './legal.css';

/** Links between the documents point at their files; in the app they go to its pages. */
const IN_APP: Record<string, string> = {
  'underbitraden.md': '/underbitraden',
};

/** The repository is public: a link to another of its files opens it there. */
const REPO_BLOB = 'https://github.com/Adamact/Algamo-CRM/blob/main';
const DOCS_BASE = 'https://repo.invalid/docs/legal/';

/** A relative link from docs/legal/ as its file on GitHub; anything else null. */
export function repositoryUrl(href: string): string | null {
  if (href.startsWith('#') || /^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith('//')) {
    return null;
  }
  const resolved = new URL(href, DOCS_BASE);
  return `${REPO_BLOB}${resolved.pathname}${resolved.hash}`;
}

type MdNode = { type: string; value?: string; children?: MdNode[]; data?: object };

/** "[Organisationens juridiska namn]": text to fill in, marked so it stands out. */
const PLACEHOLDER = /\[[^\]\n]+\]/g;

function remarkPlaceholders() {
  function split(node: MdNode): MdNode[] {
    if (node.type !== 'text' || !node.value || !PLACEHOLDER.test(node.value)) return [node];
    PLACEHOLDER.lastIndex = 0;
    const out: MdNode[] = [];
    let at = 0;
    for (const match of node.value.matchAll(PLACEHOLDER)) {
      if (match.index > at) out.push({ type: 'text', value: node.value.slice(at, match.index) });
      out.push({
        type: 'placeholder',
        children: [{ type: 'text', value: match[0] }],
        data: { hName: 'mark', hProperties: { className: 'legal-placeholder' } },
      });
      at = match.index + match[0].length;
    }
    if (at < node.value.length) out.push({ type: 'text', value: node.value.slice(at) });
    return out;
  }
  function walk(node: MdNode) {
    // A placeholder's own text is "[…]" again: not split a second time.
    if (!node.children || node.type === 'placeholder') return;
    node.children = node.children.flatMap(split);
    node.children.forEach(walk);
  }
  return (tree: MdNode) => walk(tree);
}

const components: Components = {
  a({ href, children }) {
    const target = href ? IN_APP[href] : undefined;
    if (target) return <Link to={target}>{children}</Link>;
    if (href && /^(https:|mailto:)/.test(href)) {
      return (
        <a href={href} target="_blank" rel="noopener noreferrer">
          {children}
        </a>
      );
    }
    const inRepository = href ? repositoryUrl(href) : null;
    if (inRepository) {
      return (
        <a href={inRepository} target="_blank" rel="noopener noreferrer">
          {children}
        </a>
      );
    }
    // Anything else (an unsafe scheme, an in-page anchor): plain text.
    return <>{children}</>;
  },
};

/**
 * A legal document from docs/legal/ (#114). Trusted repository content, rendered to React
 * elements: raw HTML in the Markdown is dropped (`skipHtml`), never injected.
 */
export function LegalMarkdown({ body }: { body: string }) {
  return (
    <div className="legal-document">
      <Markdown remarkPlugins={[remarkGfm, remarkPlaceholders]} skipHtml components={components}>
        {body}
      </Markdown>
    </div>
  );
}
