import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import {
  type BulkFollowUpAction,
  type BulkFollowUpResult,
  bulkFollowUps,
  fetchFollowUpQueue,
  followUpQueueKey,
  type QueueFilters,
  type QueueKind,
  type QueueRow as QueueRowData,
  type QueueSection as QueueSectionData,
  undoFollowUpAction,
} from '@/api/followUps';
import { useAssignableMembers } from '@/api/members';
import { PageHeader } from '@/components/shell/PageHeader';
import { Sheet } from '@/components/shell/Sheet';
import { useToast } from '@/components/toast/Toast';
import { BulkBar, BulkResultNotice } from '@/features/follow-ups/BulkBar';
import { QueueRow, queueRowName } from '@/features/follow-ups/QueueRow';
import { QueueSection } from '@/features/follow-ups/QueueSection';
import { QueueSidePanel } from '@/features/follow-ups/QueueSidePanel';
import { TaskQueueSection } from '@/features/follow-ups/TaskQueueSection';
import { shortDay, useFollowUpMutations } from '@/features/follow-ups/useFollowUpMutations';
import { QUEUE_ROW_ATTRIBUTE, useQueueKeyboard } from '@/features/follow-ups/useQueueKeyboard';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';
import { Can } from '@/org/Can';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';
import { handoverPath } from '@/pages/settings/members/paths';
import { useFocusTrap } from '@/lib/useFocusTrap';

import '@/features/follow-ups/follow-ups.css';
import { SuggestionQueueSection } from '@/features/meetings/StageSuggestionBanner';

/** The page's query parameters are Swedish; the API's are English. */
const OWNER_PARAM = 'ansvarig';
const KIND_PARAM = 'typ';
const SEARCH_PARAM = 'q';
// "Visa uppgifter" (#95): on unless the URL says `nej`.
const TASKS_PARAM = 'visa_uppgifter';
// `sektion=forsenade` (#97, from Översikt): Försenade opens in full ("Visa fler").
const SECTION_PARAM = 'sektion';

const KINDS = {
  alla: { kind: 'all', label: 'followUps.queue.kindAll' },
  automatiska: { kind: 'automatic', label: 'followUps.queue.kindAutomatic' },
  manuella: { kind: 'manual', label: 'followUps.queue.kindManual' },
} as const satisfies Record<string, { kind: QueueKind; label: string }>;
type KindParam = keyof typeof KINDS;

const SECTION_LABELS = {
  overdue: 'followUps.queue.sections.overdue',
  today: 'followUps.queue.sections.today',
  tasks: 'followUps.queue.sections.tasks',
  upcoming: 'followUps.queue.sections.upcoming',
  ownerless: 'followUps.queue.sections.ownerless',
} as const;
type KnownSection = keyof typeof SECTION_LABELS;

const SEARCH_DELAY_MS = 250;

function isKnown(section: QueueSectionData): section is QueueSectionData & { key: KnownSection } {
  return Object.hasOwn(SECTION_LABELS, section.key);
}

function filtersFrom(params: URLSearchParams): QueueFilters & { kindParam: KindParam } {
  const owner = params.get(OWNER_PARAM) ?? 'mina';
  const kindParam = (params.get(KIND_PARAM) ?? 'alla') as KindParam;
  const known = Object.hasOwn(KINDS, kindParam) ? kindParam : 'alla';
  return {
    owner: owner === 'mina' || owner === '' ? 'me' : owner === 'alla' ? 'all' : owner,
    kind: KINDS[known].kind,
    kindParam: known,
    q: (params.get(SEARCH_PARAM) ?? '').trim(),
    tasks: params.get(TASKS_PARAM) !== 'nej',
  };
}

/** `params` with `name` set to `value`, or without it when `value` is the default. */
function withParam(params: URLSearchParams, name: string, value: string, fallback: string) {
  const next = new URLSearchParams(params);
  if (value === fallback) next.delete(name);
  else next.set(name, value);
  return next;
}

interface BulkOutcome {
  result: BulkFollowUpResult;
  total: number;
  names: Map<string, string>;
}

/**
 * **Följ upp idag** (#90): Försenade, Idag, Uppgifter (#95: tasks due today or before,
 * hidden with "Visa uppgifter" off), Kommande (by day, collapsed) and, with Ansvarig: Alla,
 * Utan aktiv ansvarig. Filters live in the URL (`ansvarig`, `typ`, `q`, `visa_uppgifter`).
 * Rows carry the actions of #91; selected rows get the bulk bar (snooze, done, reassign).
 * "Today" comes from the server, in the organization's time zone. On a phone (#132) each
 * row is a card with **Öppna utkast** across it, without bulk selection or shortcuts, and
 * the side panel opens full screen.
 */
export function FollowUpQueuePage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const toast = useToast();
  const { refresh } = useFollowUpMutations();
  const canWrite = usePermission('records.write');
  const isMobile = useMediaQuery(MOBILE_QUERY);
  // Bulk selection needs a keyboard and a wide screen; a phone works one card at a time.
  const canSelect = canWrite && !isMobile;
  const [searchParams, setSearchParams] = useSearchParams();
  const { kindParam, ...filters } = filtersFrom(searchParams);
  const ownerParam = searchParams.get(OWNER_PARAM) || 'mina';

  const [searchText, setSearchText] = useState(filters.q);
  const [overdueAllFor, setOverdueAllFor] = useState<string | null>(() =>
    searchParams.get(SECTION_PARAM) === 'forsenade'
      ? JSON.stringify({ ...filters, tasks: false })
      : null,
  );
  const [upcomingOpen, setUpcomingOpen] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [activeId, setActiveId] = useState<string | null>(null);
  const [panelContact, setPanelContact] = useState<string | null>(null);
  // The row the panel was opened from: its follow-up gets **Öppna utkast** there (#92).
  const [panelRowId, setPanelRowId] = useState<string | null>(null);
  const [shortcuts, setShortcuts] = useState(false);
  const [outcome, setOutcome] = useState<BulkOutcome | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const ownerId = useId();
  const kindId = useId();
  const searchId = useId();

  function setParam(name: string, value: string, fallback: string) {
    setSearchParams((previous) => withParam(previous, name, value, fallback), { replace: true });
  }

  // Typing waits a moment before it becomes the URL's (and the query's) `q`.
  useEffect(() => {
    const value = searchText.trim();
    if (value === filters.q) return;
    const timer = setTimeout(
      () =>
        setSearchParams((previous) => withParam(previous, SEARCH_PARAM, value, ''), {
          replace: true,
        }),
      SEARCH_DELAY_MS,
    );
    return () => clearTimeout(timer);
  }, [searchText, filters.q, setSearchParams]);

  // "Visa fler" belongs to the follow-up filters; "Visa uppgifter" does not change it.
  const followUpFilters = { ...filters, tasks: false };
  const filterKey = JSON.stringify(followUpFilters);
  const queue = useQuery({
    queryKey: followUpQueueKey(slug, filters),
    queryFn: () => fetchFollowUpQueue(slug, filters),
    placeholderData: keepPreviousData,
  });
  const overdueAll = useQuery({
    queryKey: [...followUpQueueKey(slug, followUpFilters), 'overdue'],
    queryFn: () => fetchFollowUpQueue(slug, followUpFilters, 'overdue'),
    enabled: overdueAllFor === filterKey,
  });
  const members = useAssignableMembers();

  const data = queue.data;
  const sections = useMemo(() => {
    const all = (data?.sections ?? []).filter(isKnown);
    const fullOverdue = overdueAll.data?.sections.find((section) => section.key === 'overdue');
    return all
      .filter((section) => section.key !== 'ownerless' || filters.owner === 'all')
      .map((section) =>
        section.key === 'overdue' && fullOverdue && overdueAllFor === filterKey
          ? { ...section, rows: fullOverdue.rows, has_more: false }
          : section,
      );
  }, [data, overdueAll.data, overdueAllFor, filterKey, filters.owner]);

  const rowsById = useMemo(() => {
    const map = new Map<string, QueueRowData>();
    for (const section of sections) for (const row of section.rows) map.set(row.follow_up.id, row);
    return map;
  }, [sections]);
  const selectedRows = [...selected].flatMap((id) => rowsById.get(id) ?? []);

  function toggle(id: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function openPanel(id: string) {
    const contact = rowsById.get(id)?.contact;
    setActiveId(id);
    if (contact) {
      setPanelContact(contact.id);
      setPanelRowId(id);
    }
  }

  useQueueKeyboard({
    containerRef: listRef,
    activeId,
    setActiveId,
    onOpen: openPanel,
    onToggle: (id) => {
      if (canWrite) toggle(id);
    },
    onHelp: () => setShortcuts(true),
  });

  /** Back to the row a panel or dialog was about, so a keyboard user keeps their place. */
  function focusActiveRow() {
    const id = activeId;
    requestAnimationFrame(() => {
      const row = id
        ? listRef.current?.querySelector<HTMLElement>(
            `[${QUEUE_ROW_ATTRIBUTE}="${CSS.escape(id)}"]`,
          )
        : null;
      (row ?? listRef.current)?.focus();
    });
  }

  const unnamed = t('followUps.queue.unnamed');
  async function submitBulk(action: BulkFollowUpAction, params: Record<string, unknown>) {
    const rows = selectedRows;
    const result = await bulkFollowUps(
      slug,
      action,
      rows.map((row) => row.follow_up),
      params,
    );
    setOutcome({
      result,
      total: rows.length,
      names: new Map(rows.map((row) => [row.follow_up.id, queueRowName(row, unnamed)])),
    });
    setSelected(new Set());
    await refresh();
  }

  async function undoBulk(token: string) {
    setOutcome(null);
    try {
      await undoFollowUpAction(slug, token);
      toast({ message: t('followUps.actions.undone') });
    } catch {
      toast({ message: t('followUps.actions.undoExpired') });
    }
    await refresh();
  }

  function renderRow(row: QueueRowData) {
    const id = row.follow_up.id;
    return (
      <QueueRow
        key={id}
        row={row}
        today={data?.today ?? ''}
        maxAttempts={data?.max_attempts ?? 3}
        active={activeId === id}
        selected={canSelect ? selected.has(id) : null}
        onToggle={() => toggle(id)}
        onOpen={() => openPanel(id)}
        onFocus={() => setActiveId(id)}
      />
    );
  }

  function selectAll(ids: string[], value: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      for (const id of ids) {
        if (value) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }

  const today = data?.today ?? '';
  const dueNow =
    sections
      .filter((section) => section.key === 'overdue' || section.key === 'today')
      .reduce((sum, section) => sum + section.count, 0) +
    // Rows without an active owner are only in their own section, whatever their date.
    sections
      .filter((section) => section.key === 'ownerless')
      .flatMap((section) => section.rows)
      .filter((row) => row.follow_up.due_date <= today).length;
  const tasksDue = sections.find((section) => section.key === 'tasks')?.count ?? 0;
  const nothingAtAll = sections.every((section) => section.count === 0);

  function ownerlessHandover(section: QueueSectionData) {
    const owners = new Map<string, string>();
    for (const row of section.rows) owners.set(row.owner.user_id, row.owner.name);
    if (owners.size === 0) return null;
    return (
      <Can permission="handover.any">
        <ul className="queue-section__handover">
          {[...owners].map(([userId, name]) => (
            <li key={userId}>
              <span>{name}</span>{' '}
              <Link
                to={handoverPath(slug, userId)}
                aria-label={t('followUps.queue.handoverFrom', { name })}
              >
                {t('followUps.queue.handover')}
              </Link>
            </li>
          ))}
        </ul>
      </Can>
    );
  }

  const ownerKnown =
    ownerParam === 'mina' ||
    ownerParam === 'alla' ||
    (members.data ?? []).some((member) => member.id === ownerParam);

  return (
    <div className="queue-page">
      <PageHeader
        title={t('followUps.queue.title')}
        actions={
          isMobile ? undefined : (
            <button type="button" className="button" onClick={() => setShortcuts(true)}>
              {t('followUps.queue.keyboard.show')}
            </button>
          )
        }
      />
      <form className="queue-filters" role="search" onSubmit={(event) => event.preventDefault()}>
        <div className="queue-filters__field">
          <label htmlFor={ownerId}>{t('followUps.queue.owner')}</label>
          <select
            id={ownerId}
            value={ownerParam}
            onChange={(event) => setParam(OWNER_PARAM, event.target.value, 'mina')}
          >
            <option value="mina">{t('followUps.queue.ownerMine')}</option>
            <option value="alla">{t('followUps.queue.ownerAll')}</option>
            {(members.data ?? []).map((member) => (
              <option key={member.id} value={member.id}>
                {member.name}
              </option>
            ))}
            {!ownerKnown && <option value={ownerParam}>{t('followUps.queue.ownerOther')}</option>}
          </select>
        </div>
        <div className="queue-filters__field">
          <label htmlFor={kindId}>{t('followUps.queue.kind')}</label>
          <select
            id={kindId}
            value={kindParam}
            onChange={(event) => setParam(KIND_PARAM, event.target.value, 'alla')}
          >
            {(Object.keys(KINDS) as KindParam[]).map((value) => (
              <option key={value} value={value}>
                {t(KINDS[value].label)}
              </option>
            ))}
          </select>
        </div>
        <div className="queue-filters__field queue-filters__field--search">
          <label htmlFor={searchId}>{t('followUps.queue.search')}</label>
          <input
            id={searchId}
            type="search"
            value={searchText}
            onChange={(event) => setSearchText(event.target.value)}
          />
        </div>
        <label className="queue-filters__toggle">
          <input
            type="checkbox"
            checked={filters.tasks}
            onChange={(event) => setParam(TASKS_PARAM, event.target.checked ? 'ja' : 'nej', 'ja')}
          />{' '}
          {t('followUps.queue.showTasks')}
        </label>
      </form>

      {/* Always mounted, so screen readers announce the result when its text arrives. */}
      <p className="queue-page__announce" role="status">
        {outcome
          ? t('followUps.queue.bulk.result', {
              applied: outcome.result.applied.length,
              total: outcome.total,
            })
          : ''}
      </p>
      {outcome && (
        <BulkResultNotice
          key={outcome.result.batch_id}
          result={outcome.result}
          total={outcome.total}
          names={outcome.names}
          onUndo={(token) => void undoBulk(token)}
          onDismiss={() => setOutcome(null)}
        />
      )}

      <div
        className={panelContact ? 'queue-page__body queue-page__body--panel' : 'queue-page__body'}
      >
        <div className="queue-page__list" ref={listRef} tabIndex={-1}>
          {queue.isPending ? (
            <p role="status">{t('common.loading')}</p>
          ) : queue.isError ? (
            <p role="alert">{t('errors.generic')}</p>
          ) : (
            <>
              <SuggestionQueueSection />
              {dueNow === 0 && tasksDue === 0 && (
                <div className="queue-empty">
                  {nothingAtAll && !data?.next_due_date ? (
                    <p className="queue-empty__title">{t('followUps.queue.emptyAll')}</p>
                  ) : (
                    <>
                      <p className="queue-empty__title">{t('followUps.queue.emptyToday')}</p>
                      {data?.next_due_date && (
                        <p className="queue-empty__next">
                          {t('followUps.queue.nextDue', { date: shortDay(data.next_due_date) })}
                        </p>
                      )}
                    </>
                  )}
                </div>
              )}
              {sections.map((section) => {
                if (section.count === 0) return null;
                const label = t(SECTION_LABELS[section.key]);
                if (section.key === 'tasks') {
                  return (
                    <TaskQueueSection
                      key={section.key}
                      label={label}
                      count={section.count}
                      tasks={section.tasks ?? []}
                    />
                  );
                }
                const common = {
                  label,
                  count: section.count,
                  rows: section.rows,
                  renderRow,
                  selectedIds: canSelect ? selected : null,
                  onSelectAll: selectAll,
                };
                if (section.key === 'upcoming') {
                  return (
                    <QueueSection
                      key={section.key}
                      {...common}
                      collapsible
                      groupByDay
                      expanded={upcomingOpen}
                      onToggleExpanded={() => setUpcomingOpen((value) => !value)}
                    />
                  );
                }
                return (
                  <QueueSection
                    key={section.key}
                    {...common}
                    accent={section.key === 'overdue' ? 'danger' : undefined}
                    header={section.key === 'ownerless' ? ownerlessHandover(section) : undefined}
                    footer={
                      section.key === 'overdue' && section.has_more ? (
                        <button
                          type="button"
                          className="button queue-section__more"
                          disabled={overdueAll.isFetching}
                          onClick={() => setOverdueAllFor(filterKey)}
                        >
                          {t('followUps.queue.showMore')}
                        </button>
                      ) : undefined
                    }
                  />
                );
              })}
            </>
          )}
        </div>
        {panelContact &&
          (isMobile ? (
            <Sheet
              variant="full"
              hideHeader
              title={t('followUps.queue.panel.label')}
              onClose={() => setPanelContact(null)}
            >
              <QueueSidePanel
                contactId={panelContact}
                row={panelRowId ? rowsById.get(panelRowId) : undefined}
                onClose={() => setPanelContact(null)}
              />
            </Sheet>
          ) : (
            <QueueSidePanel
              contactId={panelContact}
              row={panelRowId ? rowsById.get(panelRowId) : undefined}
              onClose={() => {
                setPanelContact(null);
                focusActiveRow();
              }}
            />
          ))}
      </div>

      {canSelect && selectedRows.length > 0 && (
        <BulkBar
          count={selectedRows.length}
          dueDates={selectedRows.map((row) => row.follow_up.due_date)}
          onSubmit={submitBulk}
          onClear={() => setSelected(new Set())}
        />
      )}
      {shortcuts && (
        <ShortcutsDialog
          onClose={() => {
            setShortcuts(false);
            focusActiveRow();
          }}
        />
      )}
    </div>
  );
}

const SHORTCUTS = [
  ['j', 'followUps.queue.keyboard.next'],
  ['k', 'followUps.queue.keyboard.previous'],
  ['Enter', 'followUps.queue.keyboard.open'],
  ['x', 'followUps.queue.keyboard.select'],
  ['o', 'followUps.queue.keyboard.draft'],
  ['s', 'followUps.queue.keyboard.snooze'],
  ['d', 'followUps.queue.keyboard.done'],
  ['?', 'followUps.queue.keyboard.help'],
  ['Esc', 'followUps.queue.keyboard.close'],
] as const;

/** **Kortkommandon** (`?`). */
function ShortcutsDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const titleId = useId();
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    closeRef.current?.focus();
  }, []);
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Escape closes, focus back on close (#286).
  useFocusTrap(dialogPanel, true, onClose);
  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog follow-ups__dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId}>{t('followUps.queue.keyboard.title')}</h2>
        <dl className="queue-shortcuts">
          {SHORTCUTS.map(([key, label]) => (
            <div key={key} className="queue-shortcuts__item">
              <dt>
                <kbd>{key}</kbd>
              </dt>
              <dd>{t(label)}</dd>
            </div>
          ))}
        </dl>
        <div className="dialog__actions">
          <button ref={closeRef} type="button" className="button" onClick={onClose}>
            {t('followUps.close')}
          </button>
        </div>
      </div>
    </div>
  );
}
