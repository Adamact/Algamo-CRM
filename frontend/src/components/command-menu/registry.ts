import type { LucideIcon } from 'lucide-react';
import { useSyncExternalStore } from 'react';

import type sv from '@/i18n/locales/sv.json';
import type { Permission } from '@/org/usePermission';

/** Catalog keys under `commandMenu.commands` (labels are always translated). */
export type CommandLabelKey =
  `commandMenu.commands.${keyof (typeof sv)['commandMenu']['commands']}`;

export type CommandGroup = 'recent' | 'record' | 'navigate' | 'create' | 'other';

/**
 * The record page that is open (#51): `object` commands (Kopiera länk, Ny anteckning,
 * favoriter, …) act on it. Published by the record page through `setCommandRecord`.
 */
export interface CommandRecord {
  entityType: 'company' | 'person' | 'deal';
  id: string;
  name: string;
  /** Whether it is one of the user's favorites, and the action that toggles it. */
  isFavorite: boolean;
  toggleFavorite: () => Promise<void>;
  /** Opens the notes tab with a new note. */
  newNote: () => void;
  /** Copies the record's link and says so. */
  copyLink: () => Promise<void>;
}

/** What a command may use when it runs. */
export interface CommandContext {
  navigate: (to: string) => void;
  /** An app path inside the current organization, e.g. `orgPath('/companies')`. */
  orgPath: (path: string) => string;
  logout: () => Promise<void>;
  userId: string;
  /** Whether the caller has a permission in the current organization. */
  can: (permission: Permission) => boolean;
  /** The open record page, if any (`object` commands are shown only then). */
  record: CommandRecord | null;
}

export interface Command {
  id: string;
  labelKey: CommandLabelKey;
  /** `recent` is filled by the menu itself; register into the other groups. */
  group: Exclude<CommandGroup, 'recent'>;
  /** Extra search words (Swedish synonyms); matched without case or diacritics. */
  keywords?: string[];
  icon?: LucideIcon;
  shortcut?: string;
  /** `global` commands are always listed, `object` ones only on a record page (#51);
   * bulk (`selection`) actions are not listed yet. */
  availability: 'global' | 'object' | 'selection';
  /** Hidden commands are not listed at all (e.g. "Gå till Papperskorg" for Läsare). */
  isVisible?: (ctx: CommandContext) => boolean;
  /** Disabled commands are listed (aria-disabled) but cannot run. */
  isEnabled?: (ctx: CommandContext) => boolean;
  /** Short hint shown next to a disabled command, e.g. "Kommer snart". */
  disabledHintKey?: 'common.comingSoon';
  run: (ctx: CommandContext) => void | Promise<void>;
}

let commands: readonly Command[] = [];
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

/**
 * Add commands (later epics: record search, "Importera", "Följ upp idag", …). Returns the
 * function that removes exactly these commands again, e.g. as an effect cleanup. A
 * command with an id that is already registered replaces the earlier one.
 */
export function registerCommands(added: Command[]): () => void {
  const ids = new Set(added.map((command) => command.id));
  commands = [...commands.filter((command) => !ids.has(command.id)), ...added];
  emit();
  return () => {
    const before = commands.length;
    commands = commands.filter((command) => !added.includes(command));
    if (commands.length !== before) emit();
  };
}

export function getCommands(): readonly Command[] {
  return commands;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The registered commands; re-renders when commands are added or removed. */
export function useCommands(): readonly Command[] {
  return useSyncExternalStore(subscribe, getCommands, getCommands);
}

let record: CommandRecord | null = null;
const recordListeners = new Set<() => void>();

/** The record page publishes the open record (and null when it closes). */
export function setCommandRecord(next: CommandRecord | null): void {
  record = next;
  for (const listener of recordListeners) listener();
}

export function useCommandRecord(): CommandRecord | null {
  return useSyncExternalStore(
    (listener) => {
      recordListeners.add(listener);
      return () => recordListeners.delete(listener);
    },
    () => record,
    () => record,
  );
}
