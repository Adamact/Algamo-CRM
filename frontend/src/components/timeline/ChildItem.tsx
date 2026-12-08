import { CHILD_EVENT_KEYS, type ChildEventKey } from '@/components/timeline/childEventKeys';
import type { TimelineRendererProps } from '@/components/timeline/renderers';
import { actorName, TimelineRow } from '@/components/timeline/TimelineItem';
import i18n from '@/i18n';

/** A child record's event on its parent (#35), e.g. "Anna lade till taggen Grossist". */
export interface ChildPayload {
  child_entity_type: string;
  child_id: string;
  action: 'created' | 'deleted' | 'restored';
  /** A key from childEventKeys.ts. */
  message_key: string;
  params: Record<string, string | number>;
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
  return i18n.t(payload.message_key, { ...payload.params, name });
}

export function ChildItem({ item, context }: TimelineRendererProps) {
  return <TimelineRow item={item} context={context} sentence={childSentence(item)} />;
}
