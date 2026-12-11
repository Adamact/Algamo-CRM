import { useOrg } from '@/org/useOrg';

/** The permissions of src/crm/auth/permissions.py; the server sends the caller's list. */
export type Permission =
  | 'records.read'
  | 'records.write'
  | 'records.delete'
  | 'records.restore_any'
  | 'records.restore_own'
  | 'records.export'
  | 'export'
  | 'trash.read_all'
  | 'trash.read_own'
  | 'members.read'
  | 'members.invite'
  | 'members.manage'
  | 'members.manage_owners'
  | 'org.settings.update'
  | 'org.slug.update'
  | 'audit.read'
  | 'handover.any'
  | 'handover.own'
  | 'gdpr.erase'
  | 'import'
  | 'api_keys.manage'
  | 'support.grant';

/**
 * Whether the caller may do this in the current organization. UI convenience only:
 * the server checks every request (`require_permission`).
 */
export function usePermission(permission: Permission): boolean {
  return useOrg().permissions.includes(permission);
}
