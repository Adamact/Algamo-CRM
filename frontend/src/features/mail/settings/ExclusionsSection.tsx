import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components/toast/Toast';
import { ConfirmMailDialog } from '@/features/mail/settings/ConfirmMailDialog';
import { api, ApiError } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

export type ExclusionScope = 'personal' | 'org';

export interface EmailExclusion {
  id: string;
  scope: ExclusionScope;
  pattern: string;
  reason: string | null;
  purge_status: 'pending' | 'running' | 'done';
  purged_count: number;
  created_at: string;
}

const TITLE = {
  personal: 'mail.exclusions.personalTitle',
  org: 'mail.exclusions.orgTitle',
} as const;
const HELP = {
  personal: 'mail.exclusions.personalHelp',
  org: 'mail.exclusions.orgHelp',
} as const;

const PATTERN = /^(?:[^@\s]+)?@[^@\s]+\.[^@\s]+$/;

const exclusionsKey = (slug: string) => ['org', slug, 'mail', 'exclusions'] as const;

function base(slug: string): string {
  return orgPath(slug, '/mail/exclusions');
}

/**
 * Adresser som aldrig synkas (#78): the user's own list (their mailbox in this
 * organization) or, for admins, the organization-wide list. Adding an entry shows how
 * many stored messages will be purged first; the purge runs in the worker and its
 * progress shows on the entry.
 */
function Exclusions({ scope }: { scope: ExclusionScope }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const key = exclusionsKey(organization.slug);
  const patternId = useId();
  const reasonId = useId();
  const [pattern, setPattern] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [confirmCount, setConfirmCount] = useState<number | null>(null);

  const list = useQuery({
    queryKey: key,
    queryFn: () =>
      api<{ exclusions: EmailExclusion[] }>(base(organization.slug)).then((d) => d.exclusions),
    // Poll while a purge is running.
    refetchInterval: (query) =>
      (query.state.data ?? []).some((e) => e.purge_status !== 'done') ? 2000 : false,
  });
  const create = useMutation({
    mutationFn: () =>
      api<{ exclusion: EmailExclusion }>(base(organization.slug), {
        method: 'POST',
        json: { pattern: pattern.trim(), reason: reason.trim() || null, scope },
      }),
    onSuccess: () => {
      setPattern('');
      setReason('');
      setConfirmCount(null);
      toast({ message: t('mail.exclusions.added') });
      void queryClient.invalidateQueries({ queryKey: key });
    },
    onError: (caught) => {
      setConfirmCount(null);
      setError(errorText(caught));
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api<void>(`${base(organization.slug)}/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      toast({ message: t('mail.exclusions.removed') });
      void queryClient.invalidateQueries({ queryKey: key });
    },
  });

  function errorText(caught: unknown): string {
    if (caught instanceof ApiError) {
      if (caught.code === 'own_address') return t('mail.exclusions.ownAddress');
      if (caught.code === 'exclusion_exists') return t('mail.exclusions.exists');
      if (caught.code === 'invalid_exclusion_pattern') return t('mail.exclusions.invalid');
    }
    return t('mail.exclusions.failed');
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!PATTERN.test(pattern.trim())) {
      setError(t('mail.exclusions.invalid'));
      return;
    }
    try {
      const { count } = await api<{ count: number }>(`${base(organization.slug)}/dry-run`, {
        method: 'POST',
        json: { pattern: pattern.trim(), scope },
      });
      if (count > 0) setConfirmCount(count);
      else create.mutate();
    } catch (caught) {
      setError(errorText(caught));
    }
  }

  const entries = (list.data ?? []).filter((e) => e.scope === scope);
  const titleId = useId();

  return (
    <section className="mail-settings__card" aria-labelledby={titleId}>
      <h2 id={titleId}>{t(TITLE[scope])}</h2>
      <p className="mail-settings__hint">{t(HELP[scope], { org: organization.name })}</p>
      <form className="mail-settings__exclusion-form" onSubmit={onSubmit}>
        <label htmlFor={patternId}>{t('mail.exclusions.pattern')}</label>
        <input id={patternId} value={pattern} onChange={(e) => setPattern(e.target.value)} />
        <label htmlFor={reasonId}>{t('mail.exclusions.reason')}</label>
        <input id={reasonId} value={reason} onChange={(e) => setReason(e.target.value)} />
        {error && (
          <p className="mail-settings__error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="button" disabled={create.isPending || !pattern.trim()}>
          {t('mail.exclusions.add')}
        </button>
      </form>
      {entries.length > 0 && (
        <ul className="mail-settings__exclusions" aria-label={t(TITLE[scope])}>
          {entries.map((entry) => (
            <li key={entry.id}>
              <span>
                <strong>{entry.pattern}</strong>
                {entry.reason ? ` (${entry.reason})` : ''}
              </span>
              {entry.purge_status !== 'done' && (
                <span className="mail-settings__hint" role="status">
                  {t('mail.exclusions.purging', { count: entry.purged_count })}
                </span>
              )}
              <button
                type="button"
                className="button"
                disabled={remove.isPending}
                aria-label={t('mail.exclusions.removeNamed', { pattern: entry.pattern })}
                onClick={() => remove.mutate(entry.id)}
              >
                {t('mail.exclusions.remove')}
              </button>
            </li>
          ))}
        </ul>
      )}
      {confirmCount !== null && (
        <ConfirmMailDialog
          title={t('mail.exclusions.confirmTitle')}
          text={t('mail.exclusions.confirmPurge', { count: confirmCount })}
          confirmLabel={t('mail.exclusions.confirm')}
          busy={create.isPending}
          onConfirm={() => create.mutate()}
          onCancel={() => setConfirmCount(null)}
        />
      )}
    </section>
  );
}

/** The user's own never-sync list for their mailbox in this organization. */
export function ExclusionsSection() {
  return <Exclusions scope="personal" />;
}

/** The organization-wide list; admins only (the server enforces it too). */
export function OrgExclusionsSection() {
  const canManage = usePermission('org.settings.update');
  return canManage ? <Exclusions scope="org" /> : null;
}
