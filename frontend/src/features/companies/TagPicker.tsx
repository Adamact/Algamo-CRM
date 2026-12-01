import { type KeyboardEvent, useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type Tag, useCreateTag, useTags } from '@/api/tags';
import { searchKey } from '@/components/members/MemberPicker';

interface TagPickerProps {
  value: Tag[];
  onChange: (tags: Tag[]) => void;
  disabled?: boolean;
  label: string;
}

/** Taggar: a multi-select combobox; an unknown name offers "Skapa tagg ”{namn}”". */
export function TagPicker({ value, onChange, disabled = false, label }: TagPickerProps) {
  const { t } = useTranslation();
  const tags = useTags();
  const createTag = useCreateTag();
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  const inputId = useId();
  const chosen = new Set(value.map((tag) => tag.id));

  const name = query.trim();
  const matches = useMemo(() => {
    const key = searchKey(name);
    return (tags.data ?? []).filter(
      (tag) => !chosen.has(tag.id) && (!key || searchKey(tag.name).includes(key)),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `chosen` derives from `value`
  }, [tags.data, name, value]);
  const exact = (tags.data ?? []).some((tag) => searchKey(tag.name) === searchKey(name));
  const options: { id: string; label: string; tag?: Tag }[] = [
    ...matches.map((tag) => ({ id: tag.id, label: tag.name, tag })),
    ...(name && !exact ? [{ id: 'create', label: t('companies.createTag', { name }) }] : []),
  ];

  async function choose(index: number) {
    const option = options[index];
    if (!option) return;
    const tag = option.tag ?? (await createTag.mutateAsync({ name })).tag;
    if (!chosen.has(tag.id)) onChange([...value, tag]);
    setQuery('');
    setActive(0);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setOpen(true);
      setActive((index) => Math.min(index + 1, options.length - 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((index) => Math.max(index - 1, 0));
    } else if (event.key === 'Enter') {
      if (open && options.length > 0) {
        event.preventDefault();
        void choose(active);
      }
    } else if (event.key === 'Escape') {
      setOpen(false);
    } else if (event.key === 'Backspace' && !query && value.length > 0) {
      onChange(value.slice(0, -1));
    }
  }

  return (
    <div className="tag-picker">
      <label htmlFor={inputId}>{label}</label>
      <ul className="tag-picker__chips" aria-label={label}>
        {value.map((tag) => (
          <li key={tag.id} className="tag-picker__chip">
            {tag.name}
            {!disabled && (
              <button
                type="button"
                aria-label={t('companies.removeTag', { name: tag.name })}
                onClick={() => onChange(value.filter((other) => other.id !== tag.id))}
              >
                ×
              </button>
            )}
          </li>
        ))}
      </ul>
      {!disabled && (
        <div className="tag-picker__field">
          <input
            id={inputId}
            type="text"
            role="combobox"
            aria-expanded={open && options.length > 0}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={open && options[active] ? `${listId}-${active}` : undefined}
            placeholder={t('companies.tagPlaceholder')}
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
    </div>
  );
}
