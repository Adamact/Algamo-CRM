import { useTranslation } from 'react-i18next';

import { PageHeader } from '@/components/shell/PageHeader';
import { orgPath, useOrg } from '@/org/useOrg';

import '@/features/batch-outreach/batch-outreach.css';

const SECTIONS = [
  ['batchOutreach.guide.how.title', 'batchOutreach.guide.how.text'],
  ['batchOutreach.guide.pace.title', 'batchOutreach.guide.pace.text'],
  ['batchOutreach.guide.limits.title', 'batchOutreach.guide.limits.text'],
  ['batchOutreach.guide.reputation.title', 'batchOutreach.guide.reputation.text'],
  ['batchOutreach.guide.optOut.title', 'batchOutreach.guide.optOut.text'],
] as const;
const LIMITS_URL =
  'https://learn.microsoft.com/office365/servicedescriptions/exchange-online-service-description/exchange-online-limits#sending-limits';

/** `/o/:orgSlug/utskick/guide` (#145): how batch drafts work and how to send them calmly. */
export function BatchOutreachGuidePage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  return (
    <>
      <PageHeader
        title={t('batchOutreach.guide.title')}
        breadcrumbs={[
          { label: t('batchOutreach.list.title'), to: orgPath(organization.slug, '/utskick') },
          { label: t('batchOutreach.guide.title') },
        ]}
      />
      <article className="batch-outreach batch-outreach__guide">
        {SECTIONS.map(([title, text]) => (
          <section key={title}>
            <h2>{t(title)}</h2>
            <p>{t(text)}</p>
          </section>
        ))}
        <p>
          <a href={LIMITS_URL} target="_blank" rel="noreferrer">
            {t('batchOutreach.guide.microsoftLink')}
          </a>
        </p>
      </article>
    </>
  );
}
