import { useQuery } from '@tanstack/react-query';
import { type KeyboardEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { DealLink } from '@/api/deals';
import type { Person } from '@/api/people';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

interface ContactComboboxProps {
  value: DealLink | null;
  onChange: (contact: DealLink | null) => void;
  /** The deal's company: its people are listed first. */
  companyId: string | null;
  disabled?: boolean;
  label: string;
}

/** Kontaktperson on a deal: the company's people first, then everyone matching. */
export function ContactCombobox({
  value,
  onChange,
  companyId,
  disabled = false,
  label,
}: ContactComboboxProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const inputId = useId();
  const listId = useId();
  const search = useQuery({
    queryKey: ['org', organization.slug, 'people', 'pick', query, companyId],
    queryFn: async () => {
      const params = new URLSearchParams({ limit: '8' });
      if (query.trim()) params.set('q', query.trim());
      const all = await api<{ people: Person[] }>(
        orgPath(organization.slug, `/people?${params.toString()}`),
      );
      if (!companyId) return all.people;
      params.set('company_id', companyId);
      const theirs = await api<{ people: Person[] }>(
        orgPath(organization.slug, `/people?${params.toString()}`),
      );
      const seen = new Set(theirs.people.map((p) => p.id));
      return [...theirs.people, ...all.people.filter((p) => !seen.has(p.id))];
    },
    enabled: open && !disabled,
  });
  const options = (search.data ?? []).slice(0, 10);

  function choose(index: number) {
    const person = options[index];
    if (!person) return;
    onChange({ id: person.id, name: person.display_name, deleted: false });
    setQuery('');
    setOpen(false);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setOpen(true);
      setActive((i) => Math.min(i + 1, options.length - 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((i) => Math.max(i - 1, 0));
    } else if (event.key === 'Enter' && open && options.length > 0) {
      event.preventDefault();
      choose(active);
    } else if (event.key === 'Escape') {
      setOpen(false);
    }
  }

  return (
    <div className="company-form__field">
      <label htmlFor={inputId}>{label}</label>
      {value ? (
        <span className="tag-picker__chip person-form__company">
          {value.deleted ? t('records.deletedName', { name: value.name ?? '' }) : value.name}
          {!disabled && (
            <button
              type="button"
              aria-label={t('people.removeCompany', { name: value.name ?? '' })}
              onClick={() => onChange(null)}
            >
              ×
            </button>
          )}
        </span>
      ) : (
        !disabled && (
          <div className="tag-picker__field">
            <input
              id={inputId}
              type="text"
              role="combobox"
              aria-expanded={open && options.length > 0}
              aria-controls={listId}
              aria-autocomplete="list"
              aria-activedescendant={open && options[active] ? `${listId}-${active}` : undefined}
              placeholder={t('deals.contactPlaceholder')}
              value={query}
              onFocus={() => setOpen(true)}
              onBlur={() => setOpen(false)}
              onChange={(event) => {
                setQuery(event.target.value);
                setActive(0);
                setOpen(true);
              }}
              onKeyDown={onKeyDown}
            />
            {open && options.length > 0 && (
              <ul id={listId} role="listbox" aria-label={label} className="tag-picker__list">
                {options.map((person, index) => (
                  <li
                    key={person.id}
                    id={`${listId}-${index}`}
                    role="option"
                    aria-selected={index === active}
                    className="tag-picker__option"
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => choose(index)}
                  >
                    {person.display_name}
                    {person.company && (
                      <span className="member-picker__detail"> · {person.company.name}</span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )
      )}
    </div>
  );
}
