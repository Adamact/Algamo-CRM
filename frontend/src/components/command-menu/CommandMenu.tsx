import {
  type KeyboardEvent,
  type MouseEvent,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import { DEFAULT_COMMANDS } from '@/components/command-menu/defaultCommands';
import { matchesQuery } from '@/components/command-menu/normalize';
import {
  type Command,
  type CommandContext,
  type CommandGroup,
  registerCommands,
  useCommands,
} from '@/components/command-menu/registry';
import { onOpenCommandMenu } from '@/lib/commandBus';
import { useLogout } from '@/lib/session';
import { readStorage, writeStorage } from '@/lib/storage';
import { orgPath, useOrg } from '@/org/useOrg';

import './CommandMenu.css';

const RECENT_LIMIT = 5;
const GROUP_ORDER: CommandGroup[] = ['recent', 'navigate', 'create', 'other'];
const GROUP_LABEL = {
  recent: 'commandMenu.groups.recent',
  navigate: 'commandMenu.groups.navigate',
  create: 'commandMenu.groups.create',
  other: 'commandMenu.groups.other',
} as const satisfies Record<CommandGroup, string>;

/** Per user id: a shared computer does not show one user's recents to the next. */
export function recentStorageKey(userId: string): string {
  return `crm.commandMenu.recent.${userId}`;
}

function readRecent(userId: string): string[] {
  try {
    const value: unknown = JSON.parse(readStorage(recentStorageKey(userId)) ?? '[]');
    return Array.isArray(value)
      ? value.filter((id): id is string => typeof id === 'string').slice(0, RECENT_LIMIT)
      : [];
  } catch {
    return [];
  }
}

function rememberRecent(userId: string, id: string): void {
  const next = [id, ...readRecent(userId).filter((other) => other !== id)].slice(0, RECENT_LIMIT);
  writeStorage(recentStorageKey(userId), JSON.stringify(next));
}

interface Item {
  key: string;
  group: CommandGroup;
  command: Command;
  label: string;
  enabled: boolean;
}

/**
 * ⌘K / Ctrl+K command menu: a modal dialog with the ARIA combobox + listbox pattern.
 * Opens on the `openCommandMenu` event (shortcut and the sidebar's "Sök"); Esc or a click
 * outside closes it and focus returns to where it was. Commands come from the registry
 * (`registerCommands`); this component registers the default ones.
 */
export function CommandMenu({ userId }: { userId: string }) {
  const [open, setOpen] = useState(false);
  const returnFocus = useRef<HTMLElement | null>(null);
  const navigate = useNavigate();
  const logout = useLogout();
  const { organization, permissions } = useOrg();

  useEffect(() => registerCommands(DEFAULT_COMMANDS), []);
  useEffect(
    () =>
      onOpenCommandMenu(() => {
        setOpen((wasOpen) => {
          if (!wasOpen) returnFocus.current = document.activeElement as HTMLElement | null;
          return true;
        });
      }),
    [],
  );

  const close = useCallback(() => {
    setOpen(false);
    // After the dialog is gone; a command that navigates moves focus on its own.
    queueMicrotask(() => returnFocus.current?.focus?.());
  }, []);

  const ctx = useMemo<CommandContext>(
    () => ({
      navigate: (to) => void navigate(to),
      orgPath: (path) => orgPath(organization.slug, path),
      logout,
      userId,
      can: (permission) => permissions.includes(permission),
    }),
    [navigate, organization.slug, logout, userId, permissions],
  );

  if (!open) return null;
  return <CommandDialog ctx={ctx} onClose={close} />;
}

function CommandDialog({ ctx, onClose }: { ctx: CommandContext; onClose: () => void }) {
  const { t } = useTranslation();
  const commands = useCommands();
  const listId = useId();
  const optionPrefix = useId();
  const [query, setQuery] = useState('');
  const [recentIds] = useState(() => readRecent(ctx.userId));

  const items = useMemo<Item[]>(() => {
    const global = commands.filter(
      (command) => command.availability === 'global' && (command.isVisible?.(ctx) ?? true),
    );
    const toItem = (command: Command, group: CommandGroup): Item => ({
      key: `${group}:${command.id}`,
      group,
      command,
      label: t(command.labelKey),
      enabled: command.isEnabled?.(ctx) ?? true,
    });
    const result: Item[] = [];
    if (!query.trim()) {
      for (const id of recentIds) {
        const command = global.find((candidate) => candidate.id === id);
        if (command) {
          const item = toItem(command, 'recent');
          if (item.enabled) result.push(item);
        }
      }
    }
    for (const group of GROUP_ORDER.slice(1)) {
      for (const command of global.filter((candidate) => candidate.group === group)) {
        const item = toItem(command, group);
        if (matchesQuery(query, item.label, command.keywords)) result.push(item);
      }
    }
    return result;
  }, [commands, ctx, query, recentIds, t]);

  const firstEnabled = items.findIndex((item) => item.enabled);
  // The highlighted option belongs to the query it was chosen for; typing starts again at
  // the first enabled option.
  const [selection, setSelection] = useState({ query: '', index: -1 });
  const chosen = selection.query === query ? selection.index : -1;
  const active = items[chosen]?.enabled ? chosen : firstEnabled;
  const setActive = (index: number) => setSelection({ query, index });
  const activeItem = items[active];
  const optionId = (index: number) => `${optionPrefix}-${index}`;

  useEffect(() => {
    if (active >= 0)
      document.getElementById(optionId(active))?.scrollIntoView?.({ block: 'nearest' });
  });

  function run(item: Item | undefined) {
    if (!item?.enabled) return;
    rememberRecent(ctx.userId, item.command.id);
    onClose();
    void item.command.run(ctx);
  }

  function move(step: 1 | -1, from = active) {
    if (items.length === 0) return;
    for (let i = 1; i <= items.length; i += 1) {
      const index = (from + step * i + items.length * 2) % items.length;
      if (items[index]?.enabled) {
        setActive(index);
        return;
      }
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        move(1);
        break;
      case 'ArrowUp':
        event.preventDefault();
        move(-1);
        break;
      case 'Home':
        event.preventDefault();
        move(1, -1);
        break;
      case 'End':
        event.preventDefault();
        move(-1, items.length);
        break;
      case 'Enter':
        event.preventDefault();
        run(activeItem);
        break;
      case 'Escape':
        event.preventDefault();
        event.stopPropagation();
        onClose();
        break;
      case 'Tab':
        // Focus stays in the dialog: the input is its only tab stop.
        event.preventDefault();
        break;
      default:
    }
  }

  function onBackdropMouseDown(event: MouseEvent<HTMLDivElement>) {
    if (event.target === event.currentTarget) onClose();
  }

  const groups = GROUP_ORDER.map((group) => ({
    group,
    entries: items.map((item, index) => ({ item, index })).filter((e) => e.item.group === group),
  })).filter((section) => section.entries.length > 0);

  return (
    <div className="command-menu__backdrop" onMouseDown={onBackdropMouseDown}>
      <div
        className="command-menu"
        role="dialog"
        aria-modal="true"
        aria-label={t('commandMenu.title')}
      >
        <input
          className="command-menu__input"
          role="combobox"
          aria-expanded="true"
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={activeItem ? optionId(active) : undefined}
          aria-label={t('commandMenu.placeholder')}
          placeholder={t('commandMenu.placeholder')}
          autoComplete="off"
          spellCheck={false}
          autoFocus
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={onKeyDown}
        />
        <div
          className="command-menu__list"
          id={listId}
          role="listbox"
          aria-label={t('commandMenu.title')}
        >
          {groups.map(({ group, entries }) => (
            <div key={group} role="group" aria-labelledby={`${listId}-${group}`}>
              <div id={`${listId}-${group}`} className="command-menu__group" role="presentation">
                {t(GROUP_LABEL[group])}
              </div>
              {entries.map(({ item, index }) => {
                const Icon = item.command.icon;
                return (
                  <div
                    key={item.key}
                    id={optionId(index)}
                    role="option"
                    className="command-menu__option"
                    aria-selected={index === active}
                    aria-disabled={!item.enabled}
                    onMouseMove={() => item.enabled && setActive(index)}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => run(item)}
                  >
                    {Icon && <Icon aria-hidden="true" size={16} className="command-menu__icon" />}
                    <span className="command-menu__label">{item.label}</span>
                    {!item.enabled && item.command.disabledHintKey && (
                      <span className="command-menu__hint">{t(item.command.disabledHintKey)}</span>
                    )}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
        {items.length === 0 && (
          <p className="command-menu__empty" role="status">
            {t('commandMenu.noResults')}
          </p>
        )}
      </div>
    </div>
  );
}
