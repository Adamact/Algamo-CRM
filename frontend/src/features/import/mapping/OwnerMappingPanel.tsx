import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import type { ImportTargetMember } from '@/api/imports';
import { formatCount } from '@/lib/format';

import type { OwnerChoice } from './sourceMapping';

function encode(choice: OwnerChoice | undefined): string {
  if (!choice || choice.kind === 'none') return 'none';
  return choice.kind === 'note' ? 'note' : `member:${choice.userId}`;
}

function decode(value: string): OwnerChoice {
  if (value === 'note') return { kind: 'note' };
  if (value.startsWith('member:')) return { kind: 'member', userId: value.slice(7) };
  return { kind: 'none' };
}

interface OwnerMappingPanelProps {
  distinct: [string, number][];
  members: readonly ImportTargetMember[];
  choices: Record<string, OwnerChoice>;
  disabled: boolean;
  onChange: (value: string, choice: OwnerChoice) => void;
}

/**
 * The file's "Ansvarig" values: an active member (matched by email or name), "Ingen
 * ansvarig", or "Tidigare ansvarig: X" in the import note for someone who has left.
 */
export function OwnerMappingPanel({
  distinct,
  members,
  choices,
  disabled,
  onChange,
}: OwnerMappingPanelProps) {
  const { t } = useTranslation();
  const headingId = useId();
  return (
    <section className="import-values" aria-labelledby={headingId}>
      <h3 id={headingId}>{t('imports.map.owners.heading')}</h3>
      <p className="import-map__hint">{t('imports.map.owners.intro')}</p>
      <table className="import-map__table">
        <thead>
          <tr>
            <th scope="col">{t('imports.map.owners.value')}</th>
            <th scope="col">{t('imports.map.values.count')}</th>
            <th scope="col">{t('imports.map.owners.choice')}</th>
          </tr>
        </thead>
        <tbody>
          {distinct.map(([value, count]) => (
            <tr key={value}>
              <th scope="row">{value}</th>
              <td>{formatCount(count)}</td>
              <td>
                <select
                  aria-label={t('imports.map.owners.choiceLabel', { value })}
                  value={encode(choices[value])}
                  disabled={disabled}
                  onChange={(event) => onChange(value, decode(event.target.value))}
                >
                  <optgroup label={t('imports.map.owners.members')}>
                    {members.map((member) => (
                      <option key={member.user_id} value={`member:${member.user_id}`}>
                        {member.name || member.email}
                      </option>
                    ))}
                  </optgroup>
                  <option value="none">{t('imports.map.owners.none')}</option>
                  <option value="note">{t('imports.map.owners.note')}</option>
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
