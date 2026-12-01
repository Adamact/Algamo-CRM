import { useTranslation } from 'react-i18next';
import { Navigate, NavLink, useParams } from 'react-router';

import { usePipelines } from '@/api/deals';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { orgPath, useOrg } from '@/org/useOrg';
import { useSettingsSections } from '@/settings/registry';

import './settings.css';

/** Inställningar: section navigation on the left, the chosen section on the right. */
export function SettingsLayout() {
  const { t } = useTranslation();
  const { organization, permissions } = useOrg();
  const { section } = useParams();
  const pipelines = usePipelines();
  const facts = { pipelineKinds: (pipelines.data ?? []).map((p) => p.kind) };
  const visible = useSettingsSections().filter(
    (s) => permissions.includes(s.permission) && (s.isVisible?.(facts) ?? true),
  );

  const first = visible[0];
  if (!section) {
    return first ? (
      <Navigate replace to={orgPath(organization.slug, `/settings/${first.path}`)} />
    ) : (
      <NotFoundPage />
    );
  }
  const current = visible.find((s) => s.path === section);

  return (
    <div className="settings">
      <nav className="settings__nav" aria-label={t('settings.title')}>
        <h1 className="settings__title">{t('settings.title')}</h1>
        <ul>
          {visible.map((s) => (
            <li key={s.id}>
              <NavLink to={orgPath(organization.slug, `/settings/${s.path}`)}>
                {t(s.labelKey as never)}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <div className="settings__content">{current ? current.element : <NotFoundPage />}</div>
    </div>
  );
}
