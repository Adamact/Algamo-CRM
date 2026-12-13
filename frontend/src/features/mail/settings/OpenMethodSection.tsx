import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components/toast/Toast';
import {
  DEFAULT_OPEN_METHODS,
  type DefaultOpenMethod,
  fetchMailPreferences,
  mailPreferencesKey,
  saveMailPreferences,
} from '@/features/mail/compose/api';
import { useOrg } from '@/org/useOrg';

import '@/features/mail/compose/compose.css';

/**
 * **Öppna utkast i** (#75): how the compose dialog's primary button opens a prepared
 * email. The member's own choice, per organization; without one, Gmail after a Google
 * sign-in (#124), else Outlook. Every change is audited.
 */
export function OpenMethodSection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const titleId = useId();
  const name = useId();
  const key = mailPreferencesKey(organization.slug);
  const preferences = useQuery({
    queryKey: key,
    queryFn: () => fetchMailPreferences(organization.slug),
  });
  const save = useMutation({
    mutationFn: (method: DefaultOpenMethod) =>
      saveMailPreferences(organization.slug, { default_open_method: method }),
    onSuccess: (data) => {
      queryClient.setQueryData(key, data);
      toast({ message: t('mail.openMethod.saved') });
    },
  });

  if (!preferences.data) return null;
  const current = save.isPending ? save.variables : preferences.data.default_open_method;
  return (
    <section className="mail-settings__card" aria-labelledby={titleId}>
      <h2 id={titleId}>{t('mail.openMethod.title')}</h2>
      <p className="mail-settings__hint">
        {t('mail.openMethod.hint', { organization: organization.name })}
      </p>
      <fieldset className="mail-settings__open-method" disabled={save.isPending}>
        <legend className="visually-hidden">{t('mail.openMethod.title')}</legend>
        {DEFAULT_OPEN_METHODS.map((method) => (
          <label key={method}>
            <input
              type="radio"
              name={name}
              value={method}
              checked={current === method}
              onChange={() => save.mutate(method)}
            />{' '}
            {t(`fields.membership_mail_preference.default_open_method.${method}`)}
          </label>
        ))}
      </fieldset>
      {current === 'gmail' && (
        <p className="mail-settings__hint">{t('mail.openMethod.gmailHint')}</p>
      )}
      {save.isError && <p role="alert">{t('errors.generic')}</p>}
    </section>
  );
}
