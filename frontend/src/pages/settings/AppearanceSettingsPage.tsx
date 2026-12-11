import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { saveMyPreferences } from '@/api/mePreferences';
import { PageHeader } from '@/components/shell/PageHeader';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { type Session, SESSION_QUERY_KEY, useSession } from '@/lib/session';
import { applyUiFont, DEFAULT_UI_FONT, isUiFont, UI_FONTS, type UiFont } from '@/lib/uiFont';

import './appearance.css';

const NAME_KEYS = {
  system: 'appearance.font.options.system',
  serif: 'appearance.font.options.serif',
  rounded: 'appearance.font.options.rounded',
  legible: 'appearance.font.options.legible',
  mono: 'appearance.font.options.mono',
} as const satisfies Record<UiFont, string>;

const DESCRIPTION_KEYS = {
  system: 'appearance.font.descriptions.system',
  serif: 'appearance.font.descriptions.serif',
  rounded: 'appearance.font.descriptions.rounded',
  legible: 'appearance.font.descriptions.legible',
  mono: 'appearance.font.descriptions.mono',
} as const satisfies Record<UiFont, string>;

function storedFont(session: Session | undefined): UiFont {
  const font = session?.user.ui_font;
  return isUiFont(font) ? font : DEFAULT_UI_FONT;
}

/**
 * Inställningar → Utseende: the user's own font, saved on the account (every organization
 * and device) as soon as an option is picked, and drawn at once. Each option's name is
 * set in its own font as a preview.
 */
export function AppearanceSettingsPage() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const session = useSession();
  const name = useId();
  const introId = useId();
  const [selected, setSelected] = useState<UiFont | null>(null);
  // The last font picked: an older request that fails must not undo a newer choice.
  const latest = useRef<UiFont | null>(null);

  const save = useMutation({
    mutationFn: (font: UiFont) => saveMyPreferences({ ui_font: font }),
    onSuccess: ({ ui_font }) => {
      queryClient.setQueryData<Session>(SESSION_QUERY_KEY, (old) =>
        old ? { ...old, user: { ...old.user, ui_font } } : old,
      );
    },
    onError: (_error, font) => {
      if (latest.current !== font) return;
      const stored = storedFont(queryClient.getQueryData<Session>(SESSION_QUERY_KEY));
      latest.current = null;
      setSelected(null);
      applyUiFont(stored);
    },
  });

  function choose(font: UiFont) {
    latest.current = font;
    setSelected(font);
    applyUiFont(font);
    save.mutate(font);
  }

  const current = selected ?? storedFont(session.data);

  return (
    <>
      <PageHeader title={t('settings.sections.appearance')} />
      <div className="appearance">
        <p id={introId} className="appearance__intro">
          {t('appearance.intro')}
        </p>
        <fieldset className="appearance__fonts" aria-describedby={introId}>
          <legend className="appearance__legend">{t('appearance.font.legend')}</legend>
          {UI_FONTS.map((font) => (
            <label key={font} className="appearance__option">
              <input
                type="radio"
                name={name}
                value={font}
                checked={current === font}
                aria-labelledby={`${name}-${font}-name`}
                aria-describedby={`${name}-${font}-description`}
                onChange={() => choose(font)}
              />
              <span className="appearance__text">
                <span
                  id={`${name}-${font}-name`}
                  className={`appearance__name appearance__preview--${font}`}
                >
                  {t(NAME_KEYS[font])}
                </span>
                <span
                  className={`appearance__sample appearance__preview--${font}`}
                  aria-hidden="true"
                >
                  {t('appearance.font.sample')}
                </span>
                <span id={`${name}-${font}-description`} className="appearance__description">
                  {t(DESCRIPTION_KEYS[font])}
                </span>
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
            {save.isPending && t('appearance.saving')}
            {save.isSuccess && t('appearance.saved')}
          </p>
        )}
      </div>
    </>
  );
}
