import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useDocumentTitle } from '@/lib/useDocumentTitle';

export interface Breadcrumb {
  label: string;
  to?: string;
}

interface PageHeaderProps {
  title: string;
  breadcrumbs?: Breadcrumb[];
  /** Page actions on the right, e.g. "+ Nytt företag". */
  actions?: ReactNode;
}

/** The heading row of every page. Also sets the document title "<title> · Älgamo CRM". */
export function PageHeader({ title, breadcrumbs, actions }: PageHeaderProps) {
  const { t } = useTranslation();
  useDocumentTitle(title);
  return (
    <header className="page-header">
      <div className="page-header__text">
        {breadcrumbs && breadcrumbs.length > 0 && (
          <nav aria-label={t('shell.breadcrumbs')}>
            <ol className="page-header__crumbs">
              {breadcrumbs.map((crumb) => (
                <li key={`${crumb.label}-${crumb.to ?? ''}`}>
                  {crumb.to ? <Link to={crumb.to}>{crumb.label}</Link> : crumb.label}
                </li>
              ))}
            </ol>
          </nav>
        )}
        <h1 className="page-header__title truncate" title={title}>
          {title}
        </h1>
      </div>
      {actions && <div className="page-header__actions">{actions}</div>}
    </header>
  );
}
