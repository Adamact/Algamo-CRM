import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useDismissedNotices, useDismissNotice } from '@/api/notices';
import { SUBPROCESSOR_NOTICE_KEY, subprocessorChangeIsRecent } from '@/legal/documents';
import { usePermission } from '@/org/usePermission';

import '@/features/mail/mail-banner.css';

/**
 * "Listan över underbiträden har uppdaterats" (#114): for org admins in the 30 days after
 * docs/legal/underbitraden.md changed (its `changed_at`), until they dismiss it. The
 * dismissal is per user, so every admin sees it once. Shows nothing while the dismissals
 * are loading or cannot be read.
 */
export function SubprocessorChangeBanner() {
  const { t } = useTranslation();
  const isAdmin = usePermission('org.settings.update');
  const recent = subprocessorChangeIsRecent(new Date());
  const dismissed = useDismissedNotices(isAdmin && recent);
  const dismiss = useDismissNotice();
  if (!isAdmin || !recent || !dismissed.data || dismissed.data.has(SUBPROCESSOR_NOTICE_KEY)) {
    return null;
  }
  return (
    <div className="mail-banner" role="status">
      <p>
        {t('legal.subprocessors.changed')}{' '}
        <Link to="/underbitraden" target="_blank" rel="noopener">
          {t('legal.subprocessors.show')}
        </Link>
      </p>
      <button
        type="button"
        className="button"
        onClick={() => void dismiss(SUBPROCESSOR_NOTICE_KEY).catch(() => undefined)}
      >
        {t('legal.subprocessors.dismiss')}
      </button>
    </div>
  );
}
