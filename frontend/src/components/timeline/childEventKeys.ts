/**
 * Catalogue keys of child events on a parent's timeline (#35). The server sends them as
 * `message_key` (crm.kunder.timeline_children); each takes `name` (the actor) and the
 * params its `describe` returns. Listed so check-i18n sees them; add new ones here.
 */
export const CHILD_EVENT_KEYS = [
  'kunder.child.tagAdded',
  'kunder.child.tagRemoved',
  'kunder.child.emailAdded',
  'kunder.child.emailRemoved',
  'settings.child.rangeAdded',
  'settings.child.rangeRemoved',
  'settings.child.rangeRestored',
  'settings.child.stopStageAdded',
  'settings.child.stopStageRemoved',
] as const;

export type ChildEventKey = (typeof CHILD_EVENT_KEYS)[number];
