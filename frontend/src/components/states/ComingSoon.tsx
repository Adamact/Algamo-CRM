import { useTranslation } from 'react-i18next';

import { PageHeader } from '@/components/shell/PageHeader';

/** A page that its epic has not built yet: heading plus "Kommer snart". */
export function ComingSoon({ title }: { title: string }) {
  const { t } = useTranslation();
  return (
    <>
      <PageHeader title={title} />
      <section className="state">
        <p>{t('common.comingSoon')}</p>
      </section>
    </>
  );
}
