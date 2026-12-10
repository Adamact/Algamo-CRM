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
  'kunder.child.contributionAdded.money',
  'kunder.child.contributionAdded.product',
  'kunder.child.contributionAdded.service',
  'kunder.child.contributionAdded.discount',
  'kunder.child.contributionRemoved.money',
  'kunder.child.contributionRemoved.product',
  'kunder.child.contributionRemoved.service',
  'kunder.child.contributionRemoved.discount',
  'kunder.child.contributionRestored.money',
  'kunder.child.contributionRestored.product',
  'kunder.child.contributionRestored.service',
  'kunder.child.contributionRestored.discount',
  'kunder.child.obligationAdded',
  'kunder.child.obligationRemoved',
  'kunder.child.obligationRestored',
  'kunder.child.obligationStatus.planned',
  'kunder.child.obligationStatus.in_progress',
  'kunder.child.obligationStatus.delivered',
  'kunder.child.obligationStatus.cancelled',
  'kunder.child.quoteAdded',
  'kunder.child.quoteRemoved',
  'kunder.child.quoteRestored',
  'kunder.child.quoteChanged',
  'kunder.child.quoteChangedFromTo',
  'kunder.child.quoteStatus.draft',
  'kunder.child.quoteStatus.sent',
  'kunder.child.quoteStatus.accepted',
  'kunder.child.quoteStatus.rejected',
  'kunder.child.quoteStatus.expired',
  'kunder.child.quoteStatus.withdrawn',
  'kunder.child.quoteDraftPrepared',
] as const;

export type ChildEventKey = (typeof CHILD_EVENT_KEYS)[number];
