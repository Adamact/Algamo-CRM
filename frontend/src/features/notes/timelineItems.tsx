import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { isRecordEntity, recordUrl } from '@/api/patchRecord';
import type { TimelineRendererProps } from '@/components/timeline/renderers';
import { actorName, TimelineRow } from '@/components/timeline/TimelineItem';
import i18n from '@/i18n';
import { useOrg } from '@/org/useOrg';

type Translate = (key: string, options?: Record<string, unknown>) => string;
const translate = (key: string, options?: Record<string, unknown>) =>
  (i18n.t as unknown as Translate)(key, options);

interface NotePayload {
  note_id: string;
  title: string | null;
  preview: string;
}

/** "Anna skrev en anteckning: {titel eller första raden}". */
export function NoteTimelineItem({ item, context }: TimelineRendererProps) {
  const payload = item.payload as unknown as NotePayload;
  const sentence = translate('notes.timeline', {
    name: actorName(item.actor, item.source),
    title: payload.title || payload.preview || translate('notes.untitled'),
  });
  return <TimelineRow item={item} context={context} sentence={sentence} />;
}

interface RelatedPayload {
  source_entity_type: string;
  source_id: string;
  source_name: string | null;
  source_deleted: boolean;
  action: 'created' | 'updated' | 'deleted' | 'restored' | 'erased';
  field: string | null;
  old: unknown;
  new: unknown;
  old_label: string | null;
  new_label: string | null;
  relation: 'joined' | 'left' | null;
}

const ACTION_KEYS: Record<string, string> = {
  created: 'timeline.related.created',
  deleted: 'timeline.related.deleted',
  restored: 'timeline.related.restored',
  erased: 'timeline.related.erased',
};

const TYPE_KEYS: Record<string, string> = {
  person: 'timeline.related.person',
  deal: 'timeline.related.deal',
};

function value(raw: unknown, label: string | null, options?: Record<string, string>): string {
  if (label) return label;
  if (raw === null || raw === undefined || raw === '') return translate('timeline.emptyValue');
  return options?.[String(raw)] ?? String(raw);
}

/**
 * An event of a related record (#40), e.g. on a company: "Anna Andersson (kontaktperson):
 * Status Ej kontaktad → Kontaktad", with a link to the source record.
 */
export function RelatedTimelineItem({ item, context }: TimelineRendererProps) {
  useTranslation();
  const { organization } = useOrg();
  const payload = item.payload as unknown as RelatedPayload;
  const source = payload.source_name ?? '';
  const type = translate(TYPE_KEYS[payload.source_entity_type] ?? 'timeline.related.record');
  const name = actorName(item.actor, item.source);
  let sentence: string;
  if (payload.relation === 'joined') sentence = translate('timeline.related.joined', { source });
  else if (payload.relation === 'left') sentence = translate('timeline.related.left', { source });
  else if (payload.action === 'updated' && payload.field) {
    const meta = context.related?.get(payload.source_entity_type)?.fields[payload.field];
    sentence = translate('timeline.related.changed', {
      name,
      field: meta ? translate(meta.label_key) : payload.field,
      from: value(payload.old, payload.old_label, meta?.option_labels),
      to: value(payload.new, payload.new_label, meta?.option_labels),
    });
  } else {
    sentence = translate(ACTION_KEYS[payload.action] ?? 'timeline.related.created', { name });
  }
  const label = payload.source_deleted
    ? translate('timeline.related.deletedSource', { source, type })
    : translate('timeline.related.source', { source, type });
  return (
    <TimelineRow
      item={item}
      context={context}
      sentence={sentence}
      details={
        isRecordEntity(payload.source_entity_type) ? (
          <Link
            className="timeline__source"
            to={recordUrl(organization.slug, payload.source_entity_type, payload.source_id)}
          >
            {label}
          </Link>
        ) : (
          <span className="timeline__source">{label}</span>
        )
      }
    />
  );
}
