import { useQuery } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { usePipelines } from '@/api/deals';
import { useEntityFields } from '@/api/meta';
import {
  LEGAL_BASES,
  type LegalBasis,
  type PrivacySettings,
  savePrivacySettings,
  usePrivacySettings,
  useRefreshPrivacySettings,
} from '@/api/privacy';
import { fetchRetentionCount, retentionCountKey } from '@/api/retention';
import { DpaSection } from '@/components/privacy/DpaSection';
import { GdprRequestsSection } from '@/components/privacy/GdprRequestsSection';
import { RetentionExemptions } from '@/components/privacy/RetentionExemptions';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { orgPath, useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';
import { intlLocale } from '@/i18n/locale';

import './settings.css';

const BASIS_LABELS = {
  legitimate_interest: 'fields.person.legal_basis.legitimate_interest',
  contract: 'fields.person.legal_basis.contract',
  consent: 'fields.person.legal_basis.consent',
  legal_obligation: 'fields.person.legal_basis.legal_obligation',
  other: 'fields.person.legal_basis.other',
} as const satisfies Record<LegalBasis, string>;

/**
 * Inställningar → Integritet (#111): the organization's default legal basis, its
 * balancing test ("Intresseavvägning"), the privacy notice link, how long before an
 * untouched contact is flagged for review and what is never flagged (#383). Every member
 * reads; admins edit.
 */
export function PrivacySettingsPage() {
  const { t } = useTranslation();
  const settings = usePrivacySettings();
  const canExport = usePermission('records.export');
  return (
    <>
      <PageHeader title={t('privacy.settings.title')} />
      {settings.isPending && <p>{t('common.loading')}</p>}
      {settings.isError && <p role="alert">{t('errors.generic')}</p>}
      {settings.data && <PrivacyForm settings={settings.data} />}
      <RetentionBadge />
      {canExport && <GdprRequestsSection />}
      <DpaSection />
    </>
  );
}

function PrivacyForm({ settings }: { settings: PrivacySettings }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const refresh = useRefreshPrivacySettings();
  const canEdit = usePermission('org.settings.update');
  const ids = useId();
  const [basis, setBasis] = useState<LegalBasis>(settings.default_legal_basis);
  // An empty test starts from the fictional template, which the admin must make their own.
  const [lia, setLia] = useState(settings.lia_text ?? t('privacy.settings.liaTemplate'));
  const [url, setUrl] = useState(settings.privacy_notice_url ?? '');
  const [months, setMonths] = useState(String(settings.stale_after_months));
  const [stageIds, setStageIds] = useState(settings.retention_exempt_stage_ids);
  const [statuses, setStatuses] = useState(settings.retention_exempt_company_statuses);
  const [busy, setBusy] = useState(false);
  const pipelines = usePipelines();
  const companyFields = useEntityFields('company');
  const statusOptions = companyFields.data
    ? (companyFields.data.fields.find((field) => field.name === 'status')?.options ?? [])
    : undefined;

  /**
   * The exemptions, once the stages and statuses they name have loaded: only those still
   * there, so that a stage deleted since is dropped instead of kept unseen.
   */
  function exemptions() {
    const values: Parameters<typeof savePrivacySettings>[1] = {};
    if (pipelines.data) {
      const live = new Set(pipelines.data.flatMap((p) => p.stages.map((s) => s.id)));
      values.retention_exempt_stage_ids = stageIds && stageIds.filter((id) => live.has(id));
    }
    if (statusOptions) {
      const known = new Set(statusOptions.map((o) => o.value));
      values.retention_exempt_company_statuses =
        statuses && statuses.filter((value) => known.has(value));
    }
    return values;
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      await savePrivacySettings(organization.slug, {
        default_legal_basis: basis,
        lia_text: lia.trim() || null,
        privacy_notice_url: url.trim() || null,
        stale_after_months: Number(months),
        ...exemptions(),
      });
      await refresh();
      toast({ message: t('privacy.settings.saved') });
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  const updated = settings.lia_updated_at
    ? new Intl.DateTimeFormat(intlLocale(), {
        dateStyle: 'medium',
        timeZone: organization.time_zone,
      }).format(new Date(settings.lia_updated_at))
    : null;

  return (
    <form className="settings-form" onSubmit={(event) => void submit(event)}>
      <fieldset className="settings-form" disabled={!canEdit || busy}>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-basis`}>{t('privacy.settings.defaultBasis')}</label>
          <select
            id={`${ids}-basis`}
            value={basis}
            onChange={(event) => setBasis(event.target.value as LegalBasis)}
          >
            {LEGAL_BASES.map((value) => (
              <option key={value} value={value}>
                {t(BASIS_LABELS[value])}
              </option>
            ))}
          </select>
        </div>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-lia`}>{t('privacy.settings.lia')}</label>
          <textarea
            id={`${ids}-lia`}
            rows={8}
            value={lia}
            onChange={(event) => setLia(event.target.value)}
          />
          <span className="settings-form__hint">
            {updated
              ? t('privacy.settings.liaUpdated', { date: updated })
              : t('privacy.settings.liaReview')}
          </span>
        </div>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-url`}>{t('privacy.settings.noticeUrl')}</label>
          <input
            id={`${ids}-url`}
            type="url"
            placeholder={t('privacy.settings.noticeUrlPlaceholder')}
            value={url}
            onChange={(event) => setUrl(event.target.value)}
          />
        </div>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-months`}>{t('privacy.settings.staleAfter')}</label>
          <input
            id={`${ids}-months`}
            type="number"
            min={6}
            max={120}
            value={months}
            onChange={(event) => setMonths(event.target.value)}
          />
        </div>
        <RetentionExemptions
          stageIds={stageIds}
          onStageIds={setStageIds}
          statuses={statuses}
          onStatuses={setStatuses}
          pipelines={pipelines.data}
          statusOptions={statusOptions}
          failed={pipelines.isError || companyFields.isError}
        />
        {canEdit && (
          <div>
            <button type="submit" className="button button--primary">
              {t('privacy.settings.save')}
            </button>
          </div>
        )}
      </fieldset>
    </form>
  );
}

/** "{n} kontakter att granska för gallring" with a link to the review (#117), for admins. */
function RetentionBadge() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const allowed = usePermission('gdpr.erase');
  const count = useQuery({
    queryKey: retentionCountKey(organization.slug),
    queryFn: () => fetchRetentionCount(organization.slug),
    enabled: allowed,
    retry: false,
  });
  if (!allowed) return null;
  const n = count.data?.count ?? 0;
  return (
    <section className="settings-form" aria-label={t('retention.title')}>
      <h2>{t('retention.title')}</h2>
      <p className="settings-form__hint">
        {n > 0 ? t('retention.badge', { count: n }) : t('retention.empty')}
      </p>
      <p>
        <Link to={orgPath(organization.slug, '/settings/privacy/retention')}>
          {t('retention.open')}
        </Link>
      </p>
    </section>
  );
}
