import { useQuery } from '@tanstack/react-query';
import { type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type AssignableMember, fetchAssignable } from '@/api/members';
import { OwnerCell, type OwnerInfo } from '@/components/members/OwnerCell';
import { initials } from '@/components/shell/Avatar';
import { useSession } from '@/lib/session';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

import './member-picker.css';

/** Lower case without diacritics: "Åsa" and "asa" match. */
export function searchKey(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLocaleLowerCase('sv-SE');
}

interface Option {
  id: string;
  /** null = "Ingen" (no owner). */
  userId: string | null;
  label: string;
  detail?: string;
  initials?: string;
}

interface MemberPickerProps {
  /** The current owner, null for none. */
  value: OwnerInfo | null;
  onChange: (userId: string | null) => void;
  /** Accessible name; "Ansvarig" by default. */
  label?: string;
}

/**
 * Pick the owner (Ansvarig) among active members who can edit (ARIA combobox). Search by
 * name or email ignoring case and diacritics; "Jag" and "Ingen" as shortcuts. Members
 * without `records.write` (Läsare) see the owner but cannot change it.
 */
export function MemberPicker({ value, onChange, label }: MemberPickerProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canEdit = usePermission('records.write');
  const session = useSession();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const listId = useId();
  const optionId = useId();
  const name = label ?? t('fields.common.owner.label');

  const assignable = useQuery({
    queryKey: ['org', organization.slug, 'members', 'assignable'],
    queryFn: () => fetchAssignable(organization.slug),
    enabled: canEdit && open,
  });

  const options = useMemo<Option[]>(() => {
    const members: AssignableMember[] = assignable.data?.members ?? [];
    const key = searchKey(query.trim());
    const matches = members.filter(
      (m) => !key || searchKey(m.name).includes(key) || searchKey(m.email).includes(key),
    );
    const me = members.find((m) => m.id === session.data?.user.id);
    const shortcuts: Option[] = [];
    if (!key && me) shortcuts.push({ id: 'me', userId: me.id, label: t('members.picker.me') });
    if (!key) shortcuts.push({ id: 'none', userId: null, label: t('members.picker.nobody') });
    return [
      ...shortcuts,
      ...matches.map((m) => ({
        id: m.id,
        userId: m.id,
        label: m.name,
        detail: m.email,
        initials: m.initials || initials(m.name),
      })),
    ];
  }, [assignable.data, query, session.data, t]);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  if (!canEdit) return <OwnerCell owner={value} />;

  function close() {
    setOpen(false);
    setQuery('');
    setActive(0);
    triggerRef.current?.focus();
  }

  function choose(option: Option | undefined) {
    if (!option) return;
    onChange(option.userId);
    close();
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActive((index) => Math.min(index + 1, options.length - 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((index) => Math.max(index - 1, 0));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      choose(options[active]);
    } else if (event.key === 'Escape') {
      event.preventDefault();
      close();
    }
  }

  return (
    <div className="member-picker">
      <button
        ref={triggerRef}
        type="button"
        className="member-picker__trigger"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={t('members.picker.change', { label: name })}
        onClick={() => (open ? close() : setOpen(true))}
      >
        <OwnerCell owner={value} />
      </button>
      {open && (
        <div className="member-picker__popover">
          <input
            ref={inputRef}
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-label={name}
            aria-activedescendant={options[active] ? `${optionId}-${active}` : undefined}
            placeholder={t('members.picker.search')}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActive(0);
            }}
            onKeyDown={onKeyDown}
          />
          <ul id={listId} role="listbox" aria-label={name} className="member-picker__list">
            {options.map((option, index) => (
              <li
                key={option.id}
                id={`${optionId}-${index}`}
                role="option"
                aria-selected={index === active}
                className="member-picker__option"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(option)}
                onMouseEnter={() => setActive(index)}
              >
                {option.initials && (
                  <span className="owner__avatar" aria-hidden="true">
                    {option.initials}
                  </span>
                )}
                <span className="member-picker__text">
                  <span>{option.label}</span>
                  {option.detail && <span className="member-picker__detail">{option.detail}</span>}
                </span>
              </li>
            ))}
            {assignable.isSuccess && options.length === 0 && (
              <li className="member-picker__empty" role="presentation">
                {t('members.picker.noMatch')}
              </li>
            )}
          </ul>
        </div>
      )}
    </div>
  );
}
