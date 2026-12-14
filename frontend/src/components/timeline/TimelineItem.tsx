import { type ReactNode, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { FieldChange, HistoryPayload, TimelineActor, TimelineItemData } from '@/api/timeline';
import { Avatar } from '@/components/shell/Avatar';
import {
  changeMeta,
  fieldLabel,
  formatFieldValue,
  registryLabel,
  userName,
} from '@/components/timeline/formatFieldValue';
import type { TimelineRenderContext, TimelineRendererProps } from '@/components/timeline/renderers';
import i18n from '@/i18n';
import { intlLocale } from '@/i18n/locale';
import { formatList, formatRelativeUnit } from '@/lib/format';

const MAX_NAMED_FIELDS = 3;

const RELATIVE_STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['second', 60],
  ['minute', 60],
  ['hour', 24],
  ['day', 30],
  ['month', 12],
  ['year', Infinity],
];

/** "för 3 timmar sedan", "nu", "igår"; in English "3 hours ago" (the UI language, #395). */
export function relativeTime(iso: string, now: Date): string {
  let value = (new Date(iso).getTime() - now.getTime()) / 1000;
  for (const [unit, size] of RELATIVE_STEPS) {
    if (Math.abs(value) < size) return formatRelativeUnit(Math.round(value), unit);
    value /= size;
  }
  return formatRelativeUnit(Math.round(value), 'year');
}

/** "2026-11-30 14:32" in the organization's time zone. */
export function absoluteTime(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat(intlLocale(), {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(new Date(iso));
}

/** The actor as the sentence names it. */
export function actorName(actor: TimelineActor, source?: string): string {
  // The platform admin through a support grant (#33): "{namn} (support)".
  if (actor.type === 'support' && actor.name)
    return i18n.t('timeline.support', { name: actor.name });
  if (actor.type === 'integration') {
    // A website form (#123): "Webbformulär: Boka demo"; the server names the endpoint.
    if (actor.integration === 'inbound_form' || source?.startsWith('inbound_form:')) {
      return actor.name
        ? i18n.t('timeline.inboundForm', { name: actor.name })
        : i18n.t('timeline.system');
    }
    // A public API key (#136): "API: Attestro-synk"; the server sends the key's name.
    return actor.name ? i18n.t('timeline.apiKey', { name: actor.name }) : i18n.t('timeline.api');
  }
  // One-off data migrations from the CLI (the quote backfill, #119) show as "Migrering".
  if (actor.type !== 'user') {
    if (source === 'migration') return i18n.t('timeline.migration');
    // What the newsletter service reported (#139, #141): "Nyhetsbrevssynk".
    if (source === 'newsletter_sync') return i18n.t('timeline.newsletterSync');
    // A signup on the organization's website (#143): "Anmälan till nyhetsbrevet".
    if (source === 'newsletter_signup') return i18n.t('timeline.newsletterSignup');
    // A deal moved after a booked meeting (#128): "Kalendersynk".
    if (source === 'calendar_sync') return i18n.t('timeline.calendarSync');
    // Sent and replies seen by the IMAP poll (#126): "IMAP-synk".
    if (source === 'imap_sync') return i18n.t('timeline.imapSync');
    // Sent and replies seen by the Gmail metadata sync (#125): "Gmail-synk".
    if (source === 'gmail_sync') return i18n.t('timeline.gmailSync');
    return i18n.t('timeline.system');
  }
  const name = userName({ name: actor.name, inactive: actor.inactive, unknown: actor.unknown });
  // A member's change through the Claude connector (#391): "Anna Berg via Claude".
  if (source === 'mcp') return i18n.t('timeline.viaClaude', { name });
  return name;
}

/** The shared row: avatar, sentence, time with an absolute tooltip, optional details. */
export function TimelineRow({
  item,
  context,
  sentence,
  details,
}: TimelineRendererProps & { sentence: string; details?: ReactNode }) {
  const name = actorName(item.actor, item.source);
  return (
    <li className="timeline__item">
      <Avatar name={name} />
      <div className="timeline__body">
        <p className="timeline__sentence">
          {sentence}{' '}
          <time
            className="timeline__time"
            dateTime={item.occurred_at}
            title={absoluteTime(item.occurred_at, context.timeZone)}
          >
            {relativeTime(item.occurred_at, context.now)}
          </time>
        </p>
        {details}
      </div>
    </li>
  );
}

const ACTION_KEYS = {
  created: 'timeline.created',
  deleted: 'timeline.deleted',
  restored: 'timeline.restored',
  erased: 'timeline.erased',
} as const;

/**
 * Timestamps the server sets as a consequence of another change on the same row (#347):
 * a stage move sets `stage_changed_at` (and `closed_at` on a won or lost stage), a status
 * change sets `outreach_status_changed_at`. The summary line leaves them out so one change
 * does not read as two; "Visa ändringar" still lists them (R4).
 */
const DERIVED_FIELDS: Readonly<Record<string, readonly string[]>> = {
  deal: ['stage_changed_at', 'closed_at'],
  person: ['outreach_status_changed_at'],
  email_draft: ['status_changed_at'],
};

/** The changes the summary line names: the derived ones only when nothing else changed. */
export function summaryChanges(entityType: string, changes: FieldChange[]): FieldChange[] {
  const derived = DERIVED_FIELDS[entityType] ?? [];
  const named = changes.filter((change) => !derived.includes(change.field));
  return named.length > 0 ? named : changes;
}

function fieldList(labels: string[]): string {
  if (labels.length <= MAX_NAMED_FIELDS) return formatList(labels);
  return i18n.t('timeline.moreFields', {
    fields: labels.slice(0, MAX_NAMED_FIELDS).join(', '),
    count: labels.length - MAX_NAMED_FIELDS,
  });
}

/** The sentence of a field-history item ("Anna ändrade Fas och Belopp"). */
export function historySentence(item: TimelineItemData, context: TimelineRenderContext): string {
  const payload = item.payload as unknown as HistoryPayload;
  const name = actorName(item.actor, item.source);
  const entity = registryLabel(context.entity?.definite_key, payload.entity_type);
  const file = payload.source_detail?.file_name;
  if (item.source === 'import_undo') {
    return file
      ? i18n.t('timeline.importUndone', { name, file })
      : i18n.t('timeline.importUndoneNoFile', { name });
  }
  if (payload.action === 'created' && item.source === 'quick_add') {
    return i18n.t('timeline.createdQuickAdd', { name, entity });
  }
  if (payload.action !== 'updated') {
    return i18n.t(ACTION_KEYS[payload.action], { name, entity });
  }
  const fields = context.entity?.fields;
  const owner = context.entity?.ownable;
  const [only] = payload.changes;
  if (item.source === 'handover' && payload.changes.length === 1 && only && only.field === owner) {
    const user = (value: unknown) => userName(context.users[String(value)]);
    return i18n.t('timeline.handover', { name, from: user(only.old), to: user(only.new) });
  }
  const labels = fieldList(
    summaryChanges(payload.entity_type, payload.changes).map((change) =>
      fieldLabel(change.field, fields),
    ),
  );
  if (item.source === 'import') {
    return file
      ? i18n.t('timeline.importChanged', { file, fields: labels })
      : i18n.t('timeline.importChangedNoFile', { fields: labels });
  }
  return i18n.t('timeline.updated', { name, fields: labels });
}

function ChangeValue({ text, full }: { text: string; full?: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  if (!full) return <>{text}</>;
  return (
    <>
      {open ? full : text}{' '}
      {!open && (
        <button type="button" className="timeline__link" onClick={() => setOpen(true)}>
          {t('timeline.showAll')}
        </button>
      )}
    </>
  );
}

/** Field history: created/updated/deleted/restored, with old → new per field. */
export function HistoryItem({ item, context }: TimelineRendererProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const listId = useId();
  const payload = item.payload as unknown as HistoryPayload;
  const fields = context.entity?.fields;
  const valueContext = context;
  const expandable = payload.action === 'updated' && payload.changes.length > 0;

  const details = expandable ? (
    <>
      <button
        type="button"
        className="timeline__toggle"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((value) => !value)}
      >
        {open ? t('timeline.hideChanges') : t('timeline.showChanges')}
      </button>
      {open && (
        <ul id={listId} className="timeline__changes">
          {payload.changes.map((change) => {
            const meta = changeMeta(change.field, fields);
            const oldValue = formatFieldValue(change.old, meta, valueContext);
            const newValue = formatFieldValue(change.new, meta, valueContext);
            return (
              <li key={change.field}>
                <span className="timeline__field">{fieldLabel(change.field, fields)}:</span>{' '}
                <ChangeValue {...oldValue} /> <span aria-hidden="true">→</span>
                <span className="timeline__sr">{t('timeline.changedTo')}</span>{' '}
                <ChangeValue {...newValue} />
              </li>
            );
          })}
        </ul>
      )}
    </>
  ) : undefined;

  return (
    <TimelineRow
      item={item}
      context={context}
      sentence={historySentence(item, context)}
      details={details}
    />
  );
}
