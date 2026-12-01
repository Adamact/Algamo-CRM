import { useQuery } from '@tanstack/react-query';
import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import { type CustomObject, useCustomFields } from '@/api/customFields';
import { fetchAssignable } from '@/api/members';
import { useEntityFields } from '@/api/meta';
import { TierSuggestionChip } from '@/features/attestro/TierSuggestionChip';
import { useOrg } from '@/org/useOrg';

export type CustomValues = Record<string, unknown>;

const INPUT_TYPES: Record<string, string> = {
  date: 'date',
  email: 'email',
  url: 'url',
  other: 'text',
};

/**
 * The organization's required custom fields (#47) in a create dialog: a new record must
 * have them. Other custom fields are filled in on the record page.
 */
export function RequiredCustomFields({
  objectType,
  value,
  onChange,
}: {
  objectType: CustomObject;
  value: CustomValues;
  onChange: (next: CustomValues) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const definitions = useCustomFields(objectType);
  const meta = useEntityFields(objectType);
  // Required fields, plus fields with a template hint and the fields they read (#48:
  // Uppskattad nivå with its suggestion from Fakturor/mån).
  const hinted = (meta.data?.fields ?? []).filter((f) => f.hint && f.custom_key);
  const wanted = new Set([
    ...hinted.map((f) => f.name),
    ...hinted.map((f) => f.hint?.source_field ?? ''),
  ]);
  const required = (definitions.data?.fields ?? []).filter(
    (d) => d.is_active && d.type !== 'multi_select' && (d.is_required || wanted.has(d.field_name)),
  );
  const members = useQuery({
    queryKey: ['org', organization.slug, 'members', 'assignable'],
    queryFn: () => fetchAssignable(organization.slug),
    enabled: required.some((d) => d.type === 'user'),
  });
  const prefix = useId();
  if (required.length === 0) return null;

  const set = (key: string, next: unknown) => onChange({ ...value, [key]: next });
  const hintedField = (name: string) => hinted.find((f) => f.name === name);
  // The form's values by field name (`cf_<key>`), numbers as numbers, for the chip.
  const formValues = Object.fromEntries(
    Object.entries(value).map(([key, v]) => [
      `cf_${key}`,
      typeof v === 'string' && v.trim() && !Number.isNaN(Number(v)) ? Number(v) : v,
    ]),
  );

  return (
    <fieldset className="company-form__grid custom-fields__required">
      <legend>{t('customFields.title')}</legend>
      {required.map((d) => {
        const id = `${prefix}-${d.key}`;
        const current = value[d.key];
        const options =
          meta.data?.fields
            .find((f) => f.name === d.field_name)
            ?.options?.filter((o) => o.is_active) ?? [];
        let input;
        if (d.type === 'boolean') {
          input = (
            <select
              id={id}
              value={current === undefined ? '' : String(current)}
              onChange={(e) =>
                set(d.key, e.target.value === '' ? undefined : e.target.value === 'true')
              }
            >
              <option value="">{t('bulk.choose')}</option>
              <option value="true">{t('timeline.yes')}</option>
              <option value="false">{t('timeline.no')}</option>
            </select>
          );
        } else if (d.type === 'select' || d.type === 'user') {
          const choices =
            d.type === 'select'
              ? options.map((o) => ({ value: o.value, label: o.label ?? o.value }))
              : (members.data?.members ?? []).map((m) => ({ value: m.id, label: m.name }));
          input = (
            <select
              id={id}
              value={(current as string | undefined) ?? ''}
              onChange={(e) => set(d.key, e.target.value || undefined)}
            >
              <option value="">{t('bulk.choose')}</option>
              {choices.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          );
        } else if (d.type === 'long_text') {
          input = (
            <textarea
              id={id}
              rows={2}
              value={(current as string | undefined) ?? ''}
              onChange={(e) => set(d.key, e.target.value)}
            />
          );
        } else {
          const type = INPUT_TYPES[d.type] ?? INPUT_TYPES.other;
          input = (
            <input
              id={id}
              type={type}
              inputMode={d.type === 'number' || d.type === 'money' ? 'decimal' : undefined}
              value={(current as string | undefined) ?? ''}
              onChange={(e) => set(d.key, e.target.value)}
            />
          );
        }
        return (
          <div key={d.id} className="company-form__field">
            <label htmlFor={id}>{d.label}</label>
            {input}
            {d.help_text && <span className="settings-form__hint">{d.help_text}</span>}
            {hintedField(d.field_name) && (
              <TierSuggestionChip
                field={hintedField(d.field_name)!}
                values={formValues}
                onUse={(next) => set(d.key, next)}
              />
            )}
          </div>
        );
      })}
    </fieldset>
  );
}
