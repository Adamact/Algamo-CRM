import { type KeyboardEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { createCompany, useCompanies } from '@/api/companies';
import { candidatesOf, type DuplicateCandidate } from '@/api/duplicates';
import type { PersonCompany } from '@/api/people';
import { DuplicatePanel } from '@/features/duplicates/DuplicatePanel';
import { useOrg } from '@/org/useOrg';

interface CompanyComboboxProps {
  value: PersonCompany | null;
  onChange: (company: PersonCompany | null) => void;
  disabled?: boolean;
  label: string;
}

/**
 * Företag on a person: search the organization's companies, or "+ Skapa företag ”{namn}”".
 * A company in the Papperskorg shows as "Namn (borttaget)".
 */
export function CompanyCombobox({
  value,
  onChange,
  disabled = false,
  label,
}: CompanyComboboxProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [busy, setBusy] = useState(false);
  // A likely duplicate of the company being created inline (#42): pick it or create anyway.
  const [pending, setPending] = useState<{ name: string; candidates: DuplicateCandidate[] } | null>(
    null,
  );
  const inputId = useId();
  const listId = useId();
  const companies = useCompanies(open ? query : '', 0);

  const name = query.trim();
  const matches = (companies.data?.companies ?? []).slice(0, 8);
  const exact = matches.some(
    (c) => c.name.toLocaleLowerCase('sv-SE') === name.toLocaleLowerCase('sv-SE'),
  );
  const options: { id: string; label: string; company?: PersonCompany }[] = [
    ...matches.map((c) => ({
      id: c.id,
      label: c.name,
      company: { id: c.id, name: c.name, deleted: false },
    })),
    ...(name && !exact ? [{ id: 'create', label: t('people.createCompany', { name }) }] : []),
  ];

  async function create(companyName: string, acknowledged?: string[]): Promise<boolean> {
    setBusy(true);
    try {
      const { company } = await createCompany(organization.slug, {
        name: companyName,
        org_number: null,
        domain: null,
        website_url: null,
        industry: null,
        status: null,
        lead_source: null,
        lead_source_detail: null,
        phone: null,
        address_line1: null,
        address_line2: null,
        postal_code: null,
        city: null,
        country: 'SE',
        linkedin_url: null,
        description: null,
        owner_user_id: null,
        acknowledged_duplicate_ids: acknowledged,
      });
      setPending(null);
      onChange({ id: company.id, name: company.name, deleted: false });
      return true;
    } catch (caught) {
      const candidates = candidatesOf(caught);
      if (candidates.length === 0) throw caught;
      setPending({ name: companyName, candidates });
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function choose(index: number) {
    const option = options[index];
    if (!option) return;
    if (option.company) {
      onChange(option.company);
    } else {
      await create(name);
    }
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
      void choose(active);
    } else if (event.key === 'Escape') {
      setOpen(false);
    }
  }

  return (
    <div className="company-form__field">
      <label htmlFor={inputId}>{label}</label>
      {value && (
        <span className="tag-picker__chip person-form__company">
          {value.deleted ? t('records.deletedName', { name: value.name }) : value.name}
          {!disabled && (
            <button
              type="button"
              aria-label={t('people.removeCompany', { name: value.name })}
              onClick={() => onChange(null)}
            >
              ×
            </button>
          )}
        </span>
      )}
      {!disabled && !value && (
        <div className="tag-picker__field">
          <input
            id={inputId}
            type="text"
            role="combobox"
            aria-expanded={open && options.length > 0}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={open && options[active] ? `${listId}-${active}` : undefined}
            placeholder={t('people.companyPlaceholder')}
            value={query}
            disabled={busy}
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
              {options.map((option, index) => (
                <li
                  key={option.id}
                  id={`${listId}-${index}`}
                  role="option"
                  aria-selected={index === active}
                  className="tag-picker__option"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => void choose(index)}
                >
                  {option.label}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {pending && (
        <DuplicatePanel
          candidates={pending.candidates}
          busy={busy}
          onPick={(candidate) => {
            setPending(null);
            onChange({ id: candidate.id, name: candidate.name ?? '', deleted: candidate.deleted });
          }}
          onCreateAnyway={(ids) => void create(pending.name, ids)}
        />
      )}
    </div>
  );
}
