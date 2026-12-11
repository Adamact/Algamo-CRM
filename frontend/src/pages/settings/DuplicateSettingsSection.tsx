import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { dedupeSettingsKey, fetchDedupeSettings, saveDedupeSettings } from '@/api/dedupeSettings';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

import './settings.css';

/** "https://Student.Exempel.example/" → "student.exempel.example", as the server stores it. */
export function bareDomain(input: string): string {
  return input
    .trim()
    .toLowerCase()
    .replace(/^[a-z]+:\/\//, '')
    .replace(/^www\./, '')
    .replace(/[/?#].*$/, '')
    .replace(/\.$/, '');
}

const DOMAIN = /^(?=.{1,253}$)([a-z0-9à-ÿ](?:[a-z0-9à-ÿ-]{0,61}[a-z0-9à-ÿ])?\.)+[a-zà-ÿ]{2,}$/;

/**
 * Inställningar → Dubbletter (#59): "Domäner som aldrig kopplar ihop företag". Contacts
 * on these domains (a university's student domain, say) are never grouped into one
 * company by the import or the duplicate check, like gmail.com. Every member reads;
 * admins edit. The settings service audits and history-tracks each change (#23).
 */
export function DuplicateSettingsSection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const canEdit = usePermission('org.settings.update');
  const key = dedupeSettingsKey(organization.slug);
  const titleId = useId();
  const inputId = useId();
  const errorId = useId();
  const [domain, setDomain] = useState('');
  const [error, setError] = useState<string | null>(null);

  const settings = useQuery({
    queryKey: key,
    queryFn: () => fetchDedupeSettings(organization.slug),
  });
  const domains = settings.data?.ignored_domains ?? [];
  const save = useMutation({
    mutationFn: (next: string[]) =>
      saveDedupeSettings(organization.slug, { ignored_domains: next }),
    onSuccess: (saved) => {
      queryClient.setQueryData(key, saved);
      toast({ message: t('settings.duplicates.saved') });
    },
    onError: (caught) => {
      setError(
        caught instanceof ApiError && caught.status === 422
          ? t('settings.duplicates.invalid')
          : t('settings.duplicates.failed'),
      );
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    const bare = bareDomain(domain);
    if (!DOMAIN.test(bare)) {
      setError(t('settings.duplicates.invalid'));
      return;
    }
    if (domains.includes(bare)) {
      setError(t('settings.duplicates.exists'));
      return;
    }
    save.mutate([...domains, bare], { onSuccess: () => setDomain('') });
  }

  function remove(item: string) {
    setError(null);
    save.mutate(domains.filter((entry) => entry !== item));
  }

  return (
    <>
      <PageHeader title={t('settings.sections.duplicates')} />
      {settings.isPending ? (
        <RouteSkeleton />
      ) : settings.isError ? (
        <p role="alert">{t('errors.generic')}</p>
      ) : (
        <section className="settings-form" aria-labelledby={titleId}>
          <h2 id={titleId}>{t('settings.duplicates.title')}</h2>
          <p className="settings-form__hint">{t('settings.duplicates.help')}</p>
          {domains.length === 0 ? (
            <p>{t('settings.duplicates.empty')}</p>
          ) : (
            <ul className="settings-domains" aria-label={t('settings.duplicates.title')}>
              {domains.map((item) => (
                <li key={item}>
                  <span>{item}</span>
                  {canEdit && (
                    <button
                      type="button"
                      className="button button--small"
                      disabled={save.isPending}
                      aria-label={t('settings.duplicates.removeNamed', { domain: item })}
                      onClick={() => remove(item)}
                    >
                      {t('settings.duplicates.remove')}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {canEdit ? (
            <form className="settings-domains__form" onSubmit={onSubmit} noValidate>
              <label htmlFor={inputId}>{t('settings.duplicates.domain')}</label>
              <input
                id={inputId}
                type="text"
                value={domain}
                placeholder={t('settings.duplicates.placeholder')}
                aria-invalid={error ? true : undefined}
                aria-describedby={error ? errorId : undefined}
                onChange={(event) => setDomain(event.target.value)}
              />
              <button type="submit" className="button" disabled={save.isPending || !domain.trim()}>
                {t('settings.duplicates.add')}
              </button>
              {error && (
                <p id={errorId} className="settings-form__error" role="alert">
                  {error}
                </p>
              )}
            </form>
          ) : (
            <p className="settings-form__hint">{t('settings.duplicates.readOnly')}</p>
          )}
        </section>
      )}
    </>
  );
}
