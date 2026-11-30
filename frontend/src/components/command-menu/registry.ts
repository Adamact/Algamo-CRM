import type { LucideIcon } from 'lucide-react';
import { useSyncExternalStore } from 'react';

import type sv from '@/i18n/locales/sv.json';
import type { Permission } from '@/org/usePermission';

/** Catalog keys under `commandMenu.commands` (labels are always translated). */
export type CommandLabelKey =
  `commandMenu.commands.${keyof (typeof sv)['commandMenu']['commands']}`;

export type CommandGroup = 'recent' | 'navigate' | 'create' | 'other';

/** What a command may use when it runs. */
export interface CommandContext {
  navigate: (to: string) => void;
  /** An app path inside the current organization, e.g. `orgPath('/companies')`. */
  orgPath: (path: string) => string;
  logout: () => Promise<void>;
  userId: string;
  /** Whether the caller has a permission in the current organization. */
  can: (permission: Permission) => boolean;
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
  /** Only `global` commands are shown for now; record (`object`) and bulk (`selection`)
   * actions come with the KUN epic. */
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
