import { readStorage, writeStorage } from '@/lib/storage';

/**
 * Senast besökta (#51): the last records a user opened in an organization, as ids only,
 * in localStorage per user and organization. The ⌘K menu resolves them through the
 * org-scoped search endpoint, so ids of another organization or of deleted records simply
 * do not show. No server table: this is navigation state, not data.
 */
export const RECENT_RECORDS_LIMIT = 8;

export function recentRecordsKey(userId: string, orgId: string): string {
  return `crm.recentRecords.${userId}.${orgId}`;
}

export function readRecentRecords(userId: string, orgId: string): string[] {
  try {
    const value: unknown = JSON.parse(readStorage(recentRecordsKey(userId, orgId)) ?? '[]');
    return Array.isArray(value)
      ? value.filter((id): id is string => typeof id === 'string').slice(0, RECENT_RECORDS_LIMIT)
      : [];
  } catch {
    return [];
  }
}

export function rememberRecord(userId: string, orgId: string, id: string): void {
  const next = [id, ...readRecentRecords(userId, orgId).filter((other) => other !== id)];
  writeStorage(
    recentRecordsKey(userId, orgId),
    JSON.stringify(next.slice(0, RECENT_RECORDS_LIMIT)),
  );
}
