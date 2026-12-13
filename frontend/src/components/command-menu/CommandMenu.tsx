import { Building2, Handshake, History, type LucideIcon, User, X } from 'lucide-react';
import {
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import { recordUrl } from '@/api/patchRecord';
import {
  resolveRecords,
  type SearchEntity,
  type SearchGroups,
  type SearchRecord,
  searchRecords,
} from '@/api/search';
import { DEFAULT_COMMANDS } from '@/components/command-menu/defaultCommands';
import { matchesQuery, normalize } from '@/components/command-menu/normalize';
import {
  type Command,
  type CommandContext,
  type CommandGroup,
  registerCommands,
  useCommandRecord,
  useCommands,
} from '@/components/command-menu/registry';
import { onOpenCommandMenu } from '@/lib/commandBus';
import { formatAmount } from '@/lib/money';
import { readRecentRecords, rememberRecord } from '@/lib/recentRecords';
import { useLogout } from '@/lib/session';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';
import { readStorage, writeStorage } from '@/lib/storage';
import { orgPath, useOrg } from '@/org/useOrg';
import i18n from '@/i18n';
import { systemLabel } from '@/lib/systemValues';

import './CommandMenu.css';

const RECENT_LIMIT = 5;
const SEARCH_DEBOUNCE_MS = 150;

type MenuGroup = CommandGroup | 'visited' | SearchEntity;

const GROUP_ORDER: MenuGroup[] = [
  'visited',
  'recent',
  'company',
  'person',
  'deal',
  'record',
  'navigate',
  'create',
  'other',
];
const COMMAND_GROUPS: CommandGroup[] = ['record', 'navigate', 'create', 'other'];
const GROUP_LABEL = {
  visited: 'commandMenu.groups.visited',
  recent: 'commandMenu.groups.recent',
  company: 'commandMenu.groups.company',
  person: 'commandMenu.groups.person',
  deal: 'commandMenu.groups.deal',
  record: 'commandMenu.groups.record',
  navigate: 'commandMenu.groups.navigate',
  create: 'commandMenu.groups.create',
  other: 'commandMenu.groups.other',
} as const satisfies Record<MenuGroup, string>;
const RECORD_ICONS: Record<SearchEntity, LucideIcon> = {
  company: Building2,
  person: User,
  deal: Handshake,
};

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
  group: MenuGroup;
  label: string;
  subtitle?: string;
  enabled: boolean;
  icon?: LucideIcon;
  command?: Command;
  record?: SearchRecord;
  hintKey?: 'common.comingSoon';
}

/** "Malmö · Kund", "Exempel AB · Inköpare", "Offert skickad · 990 kr/mån". */
function subtitleOf(record: SearchRecord): string {
  const parts: (string | null | undefined)[] =
    record.entity_type === 'company'
      ? [record.city, record.status && systemLabel(i18n.t, record.status_system_key, record.status)]
      : record.entity_type === 'person'
        ? [record.company, record.job_title]
        : [
            record.stage && systemLabel(i18n.t, record.stage_system_key, record.stage),
            record.amount_minor !== null
              ? formatAmount(record.amount_minor, record.currency, record.amount_interval)
              : null,
          ];
  return parts.filter(Boolean).join(' · ');
}

/**
 * The label with the query's words marked, ignoring case and diacritics (`malmo` marks
 * "Malmö"). Characters are compared one by one, so the marks line up with the original.
 */
export function highlight(label: string, query: string): ReactNode {
  const words = normalize(query).split(/\s+/).filter(Boolean);
  if (words.length === 0) return label;
  const chars = Array.from(label);
  const folded = chars.map((c) => normalize(c) || c.toLowerCase());
  const haystack = folded.join('');
  // Offsets of each character's folded text in the haystack.
  const starts: number[] = [];
  let offset = 0;
  for (const part of folded) {
    starts.push(offset);
    offset += part.length;
  }
  const marked = new Array<boolean>(chars.length).fill(false);
  for (const word of words) {
    let from = haystack.indexOf(word);
    while (from >= 0) {
      const to = from + word.length;
      starts.forEach((start, i) => {
        if (start < to && start + (folded[i]?.length ?? 1) > from) marked[i] = true;
      });
      from = haystack.indexOf(word, to);
    }
  }
  const out: ReactNode[] = [];
  let run = '';
  let runMarked = marked[0] ?? false;
  chars.forEach((c, i) => {
    if (marked[i] !== runMarked) {
      out.push(runMarked ? <mark key={i}>{run}</mark> : run);
      run = '';
      runMarked = marked[i] ?? false;
    }
    run += c;
  });
  out.push(runMarked ? <mark key="end">{run}</mark> : run);
  return out;
}

/**
 * ⌘K / Ctrl+K command menu: a modal dialog with the ARIA combobox + listbox pattern.
 * Opens on the `openCommandMenu` event (shortcut and the sidebar's "Sök"); Esc or a click
 * outside closes it and focus returns to where it was. Typing searches companies,
 * contacts and deals (#51); an empty query shows Senast besökta. Commands come from the
 * registry (`registerCommands`); this component registers the default ones.
 */
export function CommandMenu({ userId }: { userId: string }) {
  const [open, setOpen] = useState(false);
  const returnFocus = useRef<HTMLElement | null>(null);
  const navigate = useNavigate();
  const logout = useLogout();
  const { organization, permissions } = useOrg();
  const record = useCommandRecord();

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
      record,
    }),
    [navigate, organization.slug, logout, userId, permissions, record],
  );

  if (!open) return null;
  return <CommandDialog ctx={ctx} onClose={close} />;
}

/** Search results for `query` (debounced; a late answer to an older query is dropped). */
function useRecordSearch(
  query: string,
  userId: string,
): {
  groups: SearchGroups | null;
  visited: SearchRecord[];
} {
  const { organization } = useOrg();
  const [found, setFound] = useState<{ q: string; groups: SearchGroups } | null>(null);
  const [visited, setVisited] = useState<SearchRecord[]>([]);
  const trimmed = query.trim();

  useEffect(() => {
    const ids = readRecentRecords(userId, organization.id);
    if (ids.length === 0) return;
    const controller = new AbortController();
    resolveRecords(organization.slug, ids, controller.signal).then(
      (result) => setVisited(result.records),
      () => undefined,
    );
    return () => controller.abort();
  }, [organization.id, organization.slug, userId]);

  useEffect(() => {
    if (!trimmed) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      searchRecords(organization.slug, trimmed, controller.signal).then(
        (result) => {
          if (!controller.signal.aborted) setFound({ q: trimmed, groups: result.groups });
        },
        () => undefined,
      );
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [organization.slug, trimmed]);

  // Only the answer to the current query: never results of an older one.
  return { groups: found?.q === trimmed ? found.groups : null, visited };
}

function CommandDialog({ ctx, onClose }: { ctx: CommandContext; onClose: () => void }) {
  const { t } = useTranslation();
  // Full screen on a phone (#132), where there is no Esc key: a close button instead.
  const isMobile = useMediaQuery(MOBILE_QUERY);
  const { organization } = useOrg();
  const commands = useCommands();
  const listId = useId();
  const optionPrefix = useId();
  const [query, setQuery] = useState('');
  const [recentIds] = useState(() => readRecent(ctx.userId));
  const { groups: found, visited } = useRecordSearch(query, ctx.userId);

  const items = useMemo<Item[]>(() => {
    const listed = commands.filter(
      (command) =>
        (command.availability === 'global' ||
          (command.availability === 'object' && ctx.record !== null)) &&
        (command.isVisible?.(ctx) ?? true),
    );
    const toItem = (command: Command, group: MenuGroup): Item => ({
      key: `${group}:${command.id}`,
      group,
      command,
      label: t(command.labelKey),
      enabled: command.isEnabled?.(ctx) ?? true,
      icon: command.icon,
      hintKey: command.disabledHintKey,
    });
    const recordItem = (record: SearchRecord, group: MenuGroup): Item => ({
      key: `${group}:${record.id}`,
      group,
      record,
      label: record.name,
      subtitle: subtitleOf(record),
      enabled: true,
      icon: RECORD_ICONS[record.entity_type],
    });
    const result: Item[] = [];
    if (!query.trim()) {
      for (const record of visited) result.push(recordItem(record, 'visited'));
      for (const id of recentIds) {
        const command = listed.find((candidate) => candidate.id === id);
        if (command && command.availability === 'global') {
          const item = toItem(command, 'recent');
          if (item.enabled) result.push(item);
        }
      }
    } else if (found) {
      for (const entity of ['company', 'person', 'deal'] as const) {
        for (const record of found[entity]) result.push(recordItem(record, entity));
      }
    }
    for (const group of COMMAND_GROUPS) {
      for (const command of listed.filter((candidate) => candidate.group === group)) {
        const item = toItem(command, group);
        if (matchesQuery(query, item.label, command.keywords)) result.push(item);
      }
    }
    return result;
  }, [commands, ctx, query, recentIds, t, visited, found]);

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
    onClose();
    if (item.record) {
      rememberRecord(ctx.userId, organization.id, item.record.id);
      ctx.navigate(recordUrl(organization.slug, item.record.entity_type, item.record.id));
      return;
    }
    if (!item.command) return;
    if (item.command.availability === 'global') rememberRecent(ctx.userId, item.command.id);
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

  const sections = GROUP_ORDER.map((group) => ({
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
        {isMobile && (
          <button
            type="button"
            className="icon-button command-menu__close"
            onClick={onClose}
            aria-label={t('mobile.closeSearch')}
          >
            <X aria-hidden="true" size={20} />
          </button>
        )}
        <div
          className="command-menu__list"
          id={listId}
          role="listbox"
          aria-label={t('commandMenu.title')}
        >
          {sections.map(({ group, entries }) => (
            <div key={group} role="group" aria-labelledby={`${listId}-${group}`}>
              <div id={`${listId}-${group}`} className="command-menu__group" role="presentation">
                {t(GROUP_LABEL[group])}
              </div>
              {entries.map(({ item, index }) => {
                const Icon = group === 'visited' ? History : item.icon;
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
                    <span className="command-menu__label">
                      {/* One element, so the label's column puts the name on one line (#289). */}
                      <span className="command-menu__name">
                        {item.record ? highlight(item.label, query) : item.label}
                      </span>
                      {item.subtitle && (
                        <span className="command-menu__subtitle">{item.subtitle}</span>
                      )}
                    </span>
                    {!item.enabled && item.hintKey && (
                      <span className="command-menu__hint">{t(item.hintKey)}</span>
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
