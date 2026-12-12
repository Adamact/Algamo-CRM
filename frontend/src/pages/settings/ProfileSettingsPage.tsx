import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import { saveMyPreferences } from '@/api/mePreferences';
import { PageHeader } from '@/components/shell/PageHeader';
import { type Locale, SUPPORTED_LOCALES } from '@/i18n';
import { resolveLocale } from '@/i18n/locale';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { type Session, SESSION_QUERY_KEY, useSession } from '@/lib/session';
import { useOrg } from '@/org/useOrg';

import './appearance.css';

const LANGUAGE_KEYS = {
  sv: 'settings.locales.sv',
  en: 'settings.locales.en',
} as const satisfies Record<Locale, string>;

type Choice = Locale | 'org';

/**
 * Inställningar → Profil (#134): the user's own language, saved on the account (every
 * organization and device). "The organization's standard language" is no choice of one's
 * own: each organization then shows in its own standard language. Each language's name is
 * written in that language.
 */
export function ProfileSettingsPage() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const session = useSession();
  const { organization } = useOrg();
  const name = useId();
  const introId = useId();
  const orgLocale = resolveLocale(organization.locale);

  const save = useMutation({
    mutationFn: (locale: Locale | null) => saveMyPreferences({ locale }),
    // The session's locale drives the UI language (OrgLayout), so the page redraws in it.
    onSuccess: ({ locale }) => {
      queryClient.setQueryData<Session>(SESSION_QUERY_KEY, (old) =>
        old ? { ...old, user: { ...old.user, locale } } : old,
      );
    },
  });

  const stored = session.data?.user.locale;
  const current: Choice =
    stored && (SUPPORTED_LOCALES as readonly string[]).includes(stored)
      ? (stored as Locale)
      : 'org';
  const choices: Choice[] = ['org', ...SUPPORTED_LOCALES];

  return (
    <>
      <PageHeader title={t('settings.sections.profile')} />
      <div className="appearance">
        <p id={introId} className="appearance__intro">
          {t('profile.intro')}
        </p>
        <fieldset
          className="appearance__fonts"
          aria-describedby={introId}
          disabled={save.isPending}
        >
          <legend className="appearance__legend">{t('profile.language.legend')}</legend>
          {choices.map((choice) => (
            <label key={choice} className="appearance__option">
              <input
                type="radio"
                name={name}
                value={choice}
                checked={current === choice}
                onChange={() => save.mutate(choice === 'org' ? null : choice)}
              />
              <span className="appearance__text">
                {choice === 'org' ? (
                  <span className="appearance__name">
                    {t('profile.language.orgDefault', {
                      language: t(LANGUAGE_KEYS[orgLocale]),
                    })}
                  </span>
                ) : (
                  <span className="appearance__name" lang={choice}>
                    {t(LANGUAGE_KEYS[choice])}
                  </span>
                )}
              </span>
            </label>
          ))}
        </fieldset>
        {save.isError ? (
          <p className="appearance__status appearance__status--failed" role="alert">
            {save.error instanceof ApiError ? errorMessage(save.error) : t('errors.generic')}
          </p>
        ) : (
          <p className="appearance__status" role="status">
            {save.isPending && t('profile.saving')}
            {save.isSuccess && t('profile.saved')}
          </p>
        )}
      </div>
    </>
  );
}
