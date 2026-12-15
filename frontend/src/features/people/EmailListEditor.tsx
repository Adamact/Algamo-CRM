import { Star } from 'lucide-react';
import { type Ref, useId, useImperativeHandle, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { EmailDraft } from '@/api/people';

/** The same rule as the server (crm.kunder.people.EMAIL_RE), for the inline message. */
export function isValidEmail(value: string): boolean {
  return /^[^@\s]+@[^@\s]+\.[^@\s.]+$/.test(value.trim());
}

/** The list with a typed address added, or null when the address is not valid. */
function withAddress(list: EmailDraft[], typed: string): EmailDraft[] | null {
  const email = typed.trim().toLowerCase();
  if (!email || list.some((e) => e.email === email)) return list;
  if (!isValidEmail(email)) return null;
  return [...list, { email, is_primary: list.length === 0, label: 'work' }];
}

export interface EmailListHandle {
  /**
   * Adds the address still in "Ny e-postadress" and returns the whole list, for the save
   * button of the surrounding form (#350). Returns null, shows "Ogiltig e-postadress" and
   * focuses the input when the typed address is not valid.
   */
  commitPending: () => EmailDraft[] | null;
  /** Puts the cursor in "Ny e-postadress". */
  focus: () => void;
}

interface EmailListEditorProps {
  value: EmailDraft[];
  onChange: (emails: EmailDraft[]) => void;
  disabled?: boolean;
  /** A server error for an address, e.g. "E-postadressen används redan …". */
  error?: string | null;
  /** The typed, not yet added address when it is valid (for the duplicate check), else null. */
  onPendingChange?: (email: string | null) => void;
  ref?: Ref<EmailListHandle>;
}

/**
 * E-post: rows with a Primär star; "Lägg till e-postadress". The first address becomes
 * primary automatically, and removing the primary promotes the next one.
 *
 * Leaving the input does not add the address: a new row there would move the save button
 * below between mouse down and mouse up and swallow the click (#350). The form's save adds
 * it instead, through `commitPending`.
 */
export function EmailListEditor({
  value,
  onChange,
  disabled = false,
  error,
  onPendingChange,
  ref,
}: EmailListEditorProps) {
  const { t } = useTranslation();
  const ids = useId();
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState('');
  const [invalid, setInvalid] = useState(false);

  function changeDraft(text: string) {
    setDraft(text);
    setInvalid(false);
    const email = text.trim().toLowerCase();
    onPendingChange?.(isValidEmail(email) ? email : null);
  }

  function add(): EmailDraft[] | null {
    const next = withAddress(value, draft);
    if (!next) {
      setInvalid(true);
      return null;
    }
    if (next !== value) onChange(next);
    if (draft) changeDraft('');
    return next;
  }

  useImperativeHandle(ref, () => ({
    commitPending() {
      const next = add();
      if (!next) input.current?.focus();
      return next;
    },
    focus() {
      input.current?.focus();
    },
  }));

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
            ref={input}
            id={`${ids}-new`}
            type="email"
            aria-label={t('people.newEmail')}
            placeholder={t('people.newEmail')}
            value={draft}
            aria-invalid={invalid ? true : undefined}
            onChange={(event) => changeDraft(event.target.value)}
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
