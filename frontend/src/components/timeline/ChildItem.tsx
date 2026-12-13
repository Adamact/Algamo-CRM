import { CHILD_EVENT_KEYS, type ChildEventKey } from '@/components/timeline/childEventKeys';
import type { TimelineRendererProps } from '@/components/timeline/renderers';
import { registryLabel } from '@/components/timeline/formatFieldValue';
import { actorName, TimelineRow } from '@/components/timeline/TimelineItem';
import i18n from '@/i18n';
import { formatDateTime, formatMoney } from '@/lib/format';
import { systemLabel } from '@/lib/systemValues';

/** A child record's event on its parent (#35), e.g. "Anna lade till taggen Grossist". */
export interface ChildPayload {
  child_entity_type: string;
  child_id: string;
  action: 'created' | 'deleted' | 'restored';
  /** A key from childEventKeys.ts. */
  message_key: string;
  params: Record<string, string | number>;
}

/** A changed value in a sentence: "(tomt)" when empty, money from minor units. */
function changedValue(value: string | number | undefined, params: ChildPayload['params']): string {
  if (value === undefined || value === '') return i18n.t('timeline.emptyValue');
  if (params.money && typeof value === 'number') {
    return formatMoney(value / 100, String(params.currency || 'SEK'));
  }
  return String(value);
}

/**
 * The sentence's parameters: a field edit (#120) names the field by its registry label
 * and formats its old and new values.
 */
function sentenceParams(params: ChildPayload['params']): ChildPayload['params'] {
  // A meeting's time (#128): "Mötet 14 jan. 10:00 med …".
  if (typeof params.meeting_at === 'string') {
    params = { ...params, date: formatDateTime(params.meeting_at) };
  }
  // A system-defined stage or pipeline in the reader's language (#134): "Meeting booked".
  for (const [name, key] of [
    ['stage', 'stage_system_key'],
    ['pipeline', 'pipeline_system_key'],
  ] as const) {
    const systemKey = params[key];
    const stored = params[name];
    if (typeof systemKey === 'string' && typeof stored === 'string') {
      params = { ...params, [name]: systemLabel(i18n.t, systemKey, stored) };
    }
  }
  if (typeof params.field !== 'string') return params;
  return {
    ...params,
    field: registryLabel(`${params.field}.label`, params.field).toLowerCase(),
    old: changedValue(params.old, params),
    new: changedValue(params.new, params),
  };
}

const KNOWN_KEYS: ReadonlySet<string> = new Set(CHILD_EVENT_KEYS);

function isChildEventKey(key: string): key is ChildEventKey {
  return KNOWN_KEYS.has(key);
}

/** The sentence; an unknown key (a newer server) falls back to the generic change text. */
export function childSentence(item: TimelineRendererProps['item']): string {
  const payload = item.payload as unknown as ChildPayload;
  const name = actorName(item.actor, item.source);
  if (!isChildEventKey(payload.message_key)) return i18n.t('kunder.child.unknown', { name });
  return i18n.t(payload.message_key, { ...sentenceParams(payload.params), name });
}

export function ChildItem({ item, context }: TimelineRendererProps) {
  return <TimelineRow item={item} context={context} sentence={childSentence(item)} />;
}
