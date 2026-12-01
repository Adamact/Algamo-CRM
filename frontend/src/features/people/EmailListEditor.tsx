import { Star } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { EmailDraft } from '@/api/people';

/** The same rule as the server (crm.kunder.people.EMAIL_RE), for the inline message. */
export function isValidEmail(value: string): boolean {
  return /^[^@\s]+@[^@\s]+\.[^@\s.]+$/.test(value.trim());
}

interface EmailListEditorProps {
  value: EmailDraft[];
  onChange: (emails: EmailDraft[]) => void;
  disabled?: boolean;
  /** A server error for an address, e.g. "E-postadressen används redan …". */
  error?: string | null;
}

/**
 * E-post: rows with a Primär star; "Lägg till e-postadress". The first address becomes
 * primary automatically, and removing the primary promotes the next one.
 */
export function EmailListEditor({
  value,
  onChange,
  disabled = false,
  error,
}: EmailListEditorProps) {
  const { t } = useTranslation();
  const ids = useId();
  const [draft, setDraft] = useState('');
  const [invalid, setInvalid] = useState(false);

  function add() {
    const email = draft.trim().toLowerCase();
    if (!email) return;
    if (!isValidEmail(email)) {
      setInvalid(true);
      return;
    }
    if (value.some((e) => e.email === email)) {
      setDraft('');
      return;
    }
    onChange([...value, { email, is_primary: value.length === 0, label: 'work' }]);
    setDraft('');
    setInvalid(false);
  }

  function remove(index: number) {
    const removed = value[index];
    const rest = value.filter((_, i) => i !== index);
    const first = rest[0];
    if (removed?.is_primary && first) {
      onChange(rest.map((e) => ({ ...e, is_primary: e === first })));
    } else {
      onChange(rest);
    }
  }

  function makePrimary(index: number) {
    onChange(value.map((e, i) => ({ ...e, is_primary: i === index })));
  }

  return (
    <fieldset className="person-emails company-form__wide" disabled={disabled}>
      <legend>{t('fields.person_email.email.label')}</legend>
      <ul className="person-emails__list">
        {value.map((entry, index) => (
          <li key={entry.id ?? entry.email} className="person-emails__row">
            <button
              type="button"
              className="person-emails__star"
              aria-pressed={entry.is_primary}
              aria-label={t('people.makePrimary', { email: entry.email })}
              title={t('fields.person_email.is_primary.label')}
              onClick={() => makePrimary(index)}
            >
              <Star
                aria-hidden="true"
                size={16}
                fill={entry.is_primary ? 'currentColor' : 'none'}
              />
            </button>
            <span className="person-emails__address">{entry.email}</span>
            <select
              aria-label={t('people.emailType', { email: entry.email })}
              value={entry.label ?? ''}
              onChange={(event) =>
                onChange(
                  value.map((e, i) =>
                    i === index
                      ? { ...e, label: (event.target.value || null) as EmailDraft['label'] }
                      : e,
                  ),
                )
              }
            >
              <option value="">{t('companies.noValue')}</option>
              <option value="work">{t('fields.person_email.label.work')}</option>
              <option value="personal">{t('fields.person_email.label.personal')}</option>
            </select>
            <button
              type="button"
              className="button"
              aria-label={t('people.removeEmail', { email: entry.email })}
              onClick={() => remove(index)}
            >
              ×
            </button>
          </li>
        ))}
      </ul>
      {!disabled && (
        <div className="person-emails__add">
          <input
            id={`${ids}-new`}
            type="email"
            aria-label={t('people.newEmail')}
            placeholder={t('people.newEmail')}
            value={draft}
            aria-invalid={invalid ? true : undefined}
            onChange={(event) => {
              setDraft(event.target.value);
              setInvalid(false);
            }}
            onBlur={() => {
              if (draft.trim()) add();
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault();
                add();
              }
            }}
          />
          <button type="button" className="button" onClick={add}>
            {t('people.addEmail')}
          </button>
        </div>
      )}
      {invalid && <span className="company-form__error">{t('people.invalidEmail')}</span>}
      {error && <span className="company-form__error">{error}</span>}
    </fieldset>
  );
}
