import type { ReactNode } from 'react';

import type { EntityField } from '@/api/meta';
import type { RecordRow } from '@/api/records';
import { DoNotContactBadge } from '@/components/contacts/DoNotContactBadge';
import { OwnerCell } from '@/components/members/OwnerCell';
import type { NewsletterSummary } from '@/api/newsletter';
import { NewsletterStatusChip, SuppressedBadge } from '@/features/newsletter/NewsletterStatusChip';
import i18n from '@/i18n';
import { formatDate } from '@/lib/format';
import { type AmountInterval, formatAmount } from '@/lib/money';
import { systemLabel } from '@/lib/systemValues';

type Linked = { name?: string | null; deleted?: boolean } | null | undefined;

function linkedName(value: unknown): string | null {
  const link = value as Linked;
  if (!link?.name) return null;
  return link.deleted ? i18n.t('records.deletedName', { name: link.name }) : link.name;
}

/**
 * The relation field's object in the row the entity's API presents. A relation column
 * without an entry here renders empty (Motprestationer's Affär until #392).
 */
const RELATION_OBJECTS: Record<string, string> = {
  company_id: 'company',
  primary_contact_id: 'primary_contact',
  deal_id: 'deal',
  sponsorship_package_id: 'sponsorship_package',
};

/** A contact's newsletter status (#139), as `people.present` adds it; null without one. */
function newsletterOf(row: RecordRow): NewsletterSummary | null {
  return (row.newsletter as NewsletterSummary | null | undefined) ?? null;
}

/** The display name of a row (companies and deals: name; people: display_name). */
export function rowName(row: RecordRow): string {
  return String(row.display_name ?? row.name ?? '');
}

/**
 * One table cell, rendered from the field's registry type and the row as the entity's
 * own API presents it (companies, people, deals).
 */
export function renderCell(field: EntityField, row: RecordRow): ReactNode {
  const name = field.name;
  if (name === 'name' || name === 'full_name') {
    // "Kontakta inte" (#111) and "Spärrad för utskick" (#139) next to a contact's name.
    const blocked = row.do_not_contact === true;
    const suppressed = newsletterOf(row)?.status === 'suppressed';
    return blocked || suppressed ? (
      <>
        {rowName(row)}
        {blocked && <DoNotContactBadge />}
        {suppressed && <SuppressedBadge />}
      </>
    ) : (
      rowName(row)
    );
  }
  if (name === 'do_not_contact') return row.do_not_contact === true ? <DoNotContactBadge /> : '';
  if (name === 'newsletter_status') {
    const summary = newsletterOf(row);
    return summary ? <NewsletterStatusChip summary={summary} compact /> : '';
  }
  if (name === 'org_number') return (row.org_number_formatted as string | null) ?? '';
  if (name === 'phone' || name === 'mobile_phone') {
    return (row[`${name}_display`] as string | undefined) ?? (row[name] as string | null) ?? '';
  }
  if (name === 'primary_email') {
    const emails = (row.emails as { email: string; is_primary: boolean }[] | undefined) ?? [];
    return emails.find((e) => e.is_primary)?.email ?? '';
  }
  if (name === 'stage_id') {
    const stage = row.stage as { name?: string | null; system_key?: string | null } | undefined;
    return systemLabel(i18n.t, stage?.system_key, stage?.name ?? '');
  }
  if (name === 'pipeline_id') {
    const key = row.pipeline_system_key as string | null | undefined;
    return systemLabel(i18n.t, key, (row.pipeline_name as string | null) ?? '');
  }
  if (name === 'probability') {
    const value = row.effective_probability as number | null | undefined;
    return value === null || value === undefined ? '' : `${value} %`;
  }
  const value = row[name];
  if (field.custom_key) {
    // Custom fields (#47): a member's name, a one-time amount, a list.
    if (field.type === 'user') return (row[`${name}_display`] as string | null) ?? '';
    if (field.type === 'money_minor') {
      return typeof value === 'number'
        ? formatAmount(value, (row.currency as string | undefined) ?? 'SEK')
        : '';
    }
    if (Array.isArray(value)) return value.join(', ');
  }
  switch (field.type) {
    case 'select': {
      if (value === null || value === undefined || value === '') return '';
      const option = field.options?.find((o) => o.value === value);
      const label =
        option?.label ?? (option?.label_key ? i18n.t(option.label_key as never) : String(value));
      // A deactivated option (#46): records keep the value, shown as "(inaktiv)".
      return option && !option.is_active ? i18n.t('recordTable.inactiveOption', { label }) : label;
    }
    case 'user': {
      const owner = row.owner as
        { id: string; name: string; active: boolean; read_only: boolean } | null | undefined;
      return owner ? (
        <OwnerCell
          owner={{
            id: owner.id,
            name: owner.name,
            active: owner.active,
            readOnly: owner.read_only,
          }}
        />
      ) : (
        ''
      );
    }
    case 'relation':
      return linkedName(row[RELATION_OBJECTS[name] ?? '']) ?? '';
    case 'money_minor':
      return typeof value === 'number'
        ? formatAmount(
            value,
            (row.currency as string | undefined) ?? 'SEK',
            (row.amount_interval as AmountInterval | undefined) ?? 'one_time',
          )
        : '';
    case 'date':
      return typeof value === 'string' && value ? formatDate(value) : '';
    case 'tags': {
      const tags = (row.tags as { id: string; name: string }[] | undefined) ?? [];
      return (
        <span className="record-table__tags">
          {tags.map((tag) => (
            <span key={tag.id} className="tag-picker__chip">
              {tag.name}
            </span>
          ))}
        </span>
      );
    }
    case 'boolean':
      return value === true
        ? i18n.t('recordTable.yes')
        : value === false
          ? i18n.t('recordTable.no')
          : '';
    default:
      return value === null || value === undefined ? '' : String(value);
  }
}
