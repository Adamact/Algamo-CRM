import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components/toast/Toast';
import {
  fetchMailAccount,
  fetchMailOrgSettings,
  mailAccountKey,
  mailOrgSettingsKey,
  saveMailOrgSettings,
  setShareLevel,
  SHARE_LEVELS,
  type ShareLevel,
} from '@/features/mail/api';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

const LEVEL_KEYS = {
  metadata: 'mail.visibility.metadata',
  subject: 'mail.visibility.subject',
  full: 'mail.visibility.full',
} as const satisfies Record<ShareLevel, string>;

/** Admins: "Standard för nya anslutningar", the level a newly linked mailbox starts at. */
function DefaultLevel() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const selectId = useId();
  const settings = useQuery({
    queryKey: mailOrgSettingsKey(organization.slug),
    queryFn: () => fetchMailOrgSettings(organization.slug),
  });
  const save = useMutation({
    mutationFn: (value: ShareLevel) =>
      saveMailOrgSettings(organization.slug, { default_email_share_level: value }),
    onSuccess: (data) => queryClient.setQueryData(mailOrgSettingsKey(organization.slug), data),
  });
  if (!settings.data) return null;
  return (
    <div className="mail-settings__default">
      <label htmlFor={selectId}>{t('mail.visibility.defaultLabel')}</label>
      <select
        id={selectId}
        value={settings.data.default_email_share_level ?? 'subject'}
        disabled={save.isPending}
        onChange={(event) => save.mutate(event.target.value as ShareLevel)}
      >
        {SHARE_LEVELS.map((level) => (
          <option key={level} value={level}>
            {t(LEVEL_KEYS[level])}
          </option>
        ))}
      </select>
      <p className="mail-settings__hint">
        {t('mail.visibility.defaultHint', { org: organization.name })}
      </p>
    </div>
  );
}

/**
 * "Vem i {organisation} ser dina e-postmeddelanden?" (#80): how much of the member's own
 * synced email the other members of this organization see. The server applies it to every
 * read, already synced messages included.
 */
export function VisibilitySection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const canConfigure = usePermission('org.settings.update');
  const key = mailAccountKey(organization.slug);
  const card = useQuery({ queryKey: key, queryFn: () => fetchMailAccount(organization.slug) });
  const save = useMutation({
    mutationFn: (level: ShareLevel) => setShareLevel(organization.slug, level),
    onSuccess: (data) => {
      queryClient.setQueryData(key, data);
      void queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'record-emails'] });
      toast({ message: t('mail.visibility.saved') });
    },
  });
  if (!card.data) return null;
  const linked = card.data.linked_here && Boolean(card.data.share_level);
  if (!linked && !canConfigure) return null;
  const current = save.isPending ? save.variables : (card.data.share_level ?? 'subject');
  const title = t('mail.visibility.title', { org: organization.name });

  return (
    <section className="mail-settings__card" aria-label={title}>
      {linked && (
        <fieldset className="mail-settings__visibility">
          <legend>
            <h2>{title}</h2>
          </legend>
          {SHARE_LEVELS.map((level) => (
            <label key={level} className="mail-settings__toggle">
              <input
                type="radio"
                name="share-level"
                value={level}
                checked={current === level}
                disabled={save.isPending}
                onChange={() => save.mutate(level)}
              />
              {t(LEVEL_KEYS[level])}
            </label>
          ))}
          <p className="mail-settings__hint">{t('mail.visibility.note')}</p>
        </fieldset>
      )}
      {canConfigure && <DefaultLevel />}
    </section>
  );
}
