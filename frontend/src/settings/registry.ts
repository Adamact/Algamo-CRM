import type { ReactNode } from 'react';
import { useSyncExternalStore } from 'react';

import type { Permission } from '@/org/usePermission';

/**
 * One page under Inställningar. Epics register their own:
 *
 *     registerSettingsSection({ id: 'members', labelKey: 'settings.sections.members',
 *       path: 'members', permission: 'members.read', order: 20, element: <MembersPage /> });
 *
 * Sections the user lacks the permission for are hidden (the API checks again).
 */
export interface SettingsSection {
  id: string;
  /** Catalog key of the navigation label. */
  labelKey: string;
  /** `/o/:slug/settings/<path>` */
  path: string;
  permission: Permission;
  /** Position in the navigation, ascending. */
  order: number;
  element: ReactNode;
  /** Only for some organizations, e.g. Sponsorpaket with a sponsorship pipeline (#49). */
  isVisible?: (org: SettingsOrgFacts) => boolean;
}

/** What `isVisible` may look at. */
export interface SettingsOrgFacts {
  pipelineKinds: readonly string[];
  /** Integrations the platform admin turned on for the organization (#129). */
  fortnoxEnabled: boolean;
}

let sections: readonly SettingsSection[] = [];
const listeners = new Set<() => void>();

/** Register a section; returns the function that removes it again. */
export function registerSettingsSection(section: SettingsSection): () => void {
  sections = [...sections.filter((s) => s.id !== section.id), section].sort(
    (a, b) => a.order - b.order,
  );
  for (const listener of listeners) listener();
  return () => {
    sections = sections.filter((s) => s !== section);
    for (const listener of listeners) listener();
  };
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function snapshot() {
  return sections;
}

export function useSettingsSections(): readonly SettingsSection[] {
  return useSyncExternalStore(subscribe, snapshot, snapshot);
}
