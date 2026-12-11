import Markdown, { type Components } from 'react-markdown';
import { Link } from 'react-router';
import remarkGfm from 'remark-gfm';

import './legal.css';

/** Links between the documents point at their files; in the app they go to its pages. */
const IN_APP: Record<string, string> = {
  'underbitraden.md': '/underbitraden',
};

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
    // A link to another repository file has no page in the app: plain text.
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
      <Markdown remarkPlugins={[remarkGfm]} skipHtml components={components}>
        {body}
      </Markdown>
    </div>
  );
}
