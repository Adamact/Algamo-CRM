import { useTranslation } from 'react-i18next';
import { useRouteError } from 'react-router';

import { ApiError } from '@/lib/api';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

/**
 * Route error element: a page that throws while rendering or loading shows this inside
 * the shell. An ApiError carries the request id, so support can find the log line.
 */
export function RouteErrorBoundary() {
  const { t } = useTranslation();
  const error = useRouteError();
  useDocumentTitle(t('errors.generic'));
  const requestId = error instanceof ApiError ? error.requestId : null;

  return (
    <section className="state state--error" role="alert">
      <h1>{t('errors.generic')}</h1>
      {requestId && <p className="state__code">{t('errors.errorCode', { requestId })}</p>}
      <button type="button" className="button" onClick={() => window.location.reload()}>
        {t('common.retry')}
      </button>
    </section>
  );
}
