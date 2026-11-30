import { useTranslation } from 'react-i18next';

const TEST_ENVIRONMENTS = new Set(['staging', 'development']);

/** A thin top banner on staging and in development: only fictional data belongs there. */
export function EnvBanner({ appEnv }: { appEnv: string }) {
  const { t } = useTranslation();
  if (!TEST_ENVIRONMENTS.has(appEnv)) return null;
  return (
    <div className="env-banner" role="note">
      {t('shell.testEnvironment')}
    </div>
  );
}
