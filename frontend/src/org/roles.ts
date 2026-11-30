import i18n from '@/i18n';

/** The four organization roles (memberships.role). */
export type Role = 'owner' | 'admin' | 'member' | 'read_only';

export const ROLES: readonly Role[] = ['owner', 'admin', 'member', 'read_only'];

const KEYS = {
  owner: { label: 'tenancy.roles.owner.label', description: 'tenancy.roles.owner.description' },
  admin: { label: 'tenancy.roles.admin.label', description: 'tenancy.roles.admin.description' },
  member: {
    label: 'tenancy.roles.member.label',
    description: 'tenancy.roles.member.description',
  },
  read_only: {
    label: 'tenancy.roles.read_only.label',
    description: 'tenancy.roles.read_only.description',
  },
} as const;

/** "Ägare", "Administratör", "Medlem", "Läsare". */
export function roleLabel(role: Role): string {
  return i18n.t(KEYS[role].label);
}

/** One line for the role picker. */
export function roleDescription(role: Role): string {
  return i18n.t(KEYS[role].description);
}

/** Ägare: only owners grant it (`members.manage_owners`); the role picker needs to know. */
export function isOwnerRole(value: Role | null | undefined): boolean {
  return value === 'owner';
}

/** Läsare: cannot edit, so the picker warns when they are Ansvarig for records. */
export function isReadOnlyRole(value: Role | null | undefined): boolean {
  return value === 'read_only';
}
