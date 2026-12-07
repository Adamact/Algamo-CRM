import { useInfiniteQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import {
  fetchRecordEmails,
  recordEmailsKey,
  type EmailFilter,
  type EmailItem,
  type EmailRecordType,
} from '@/features/mail/api';
import { openComposeDialog } from '@/features/mail/compose/store';
import type { RecordTabProps } from '@/features/record-page/recordTabs';
import { formatDateTime } from '@/lib/format';
import { Can } from '@/org/Can';
import { orgPath, useOrg } from '@/org/useOrg';

import { EmailDetails, useEmailSentence } from './EmailTimelineItem';
import './email-timeline.css';

const FILTER_KEYS = {
  all: 'mail.timeline.filters.all',
  sent: 'mail.timeline.filters.sent',
  received: 'mail.timeline.filters.received',
  drafts: 'mail.timeline.filters.drafts',
} as const satisfies Record<EmailFilter, string>;
const FILTERS = Object.keys(FILTER_KEYS) as EmailFilter[];
/** A conversation with this many messages in a row is collapsed to one line. */
export const THREAD_MIN = 3;

export type EmailGroup =
  | { kind: 'single'; item: EmailItem }
  | { kind: 'thread'; key: string; subject: string; items: EmailItem[] };

/** Consecutive messages of one conversation, three or more, become a thread. */
export function groupThreads(items: EmailItem[]): EmailGroup[] {
  const groups: EmailGroup[] = [];
  let run: EmailItem[] = [];
  const flush = () => {
    if (run.length >= THREAD_MIN) {
      const first = run[0]!;
      const subject = run.map((i) => i.subject).find((s): s is string => Boolean(s)) ?? '';
      groups.push({ kind: 'thread', key: `thread:${first.id}`, subject, items: run });
    } else {
      run.forEach((item) => groups.push({ kind: 'single', item }));
    }
    run = [];
  };
  for (const item of items) {
    const conversation = item.type === 'message' ? item.conversation_id : null;
    const current = run[0]?.type === 'message' ? run[0].conversation_id : null;
    if (conversation && conversation === current) {
      run.push(item);
      continue;
    }
    flush();
    if (conversation) run = [item];
    else groups.push({ kind: 'single', item });
  }
  flush();
  return groups;
}

function Entry({ item }: { item: EmailItem }) {
  const sentence = useEmailSentence(item);
  return (
    <li className="email-tab__entry">
      <p className="email-tab__heading">
        {sentence} · <time dateTime={item.at}>{item.at ? formatDateTime(item.at) : ''}</time>
      </p>
      <EmailDetails item={item} />
    </li>
  );
}

function Thread({ subject, items }: { subject: string; items: EmailItem[] }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <li className="email-tab__entry email-tab__thread">
      <button
        type="button"
        className="button button--link"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {open
          ? t('mail.timeline.collapseThread')
          : t('mail.timeline.thread', { subject, count: items.length })}
      </button>
      {open && (
        <ul>
          {items.map((item) => (
            <Entry key={item.id} item={item} />
          ))}
        </ul>
      )}
    </li>
  );
}

/**
 * The E-post tab on Kontaktperson, Företag and Affär (#80): threads newest first, the
 * filter Alla / Skickade / Mottagna / Utkast, and the empty state that offers Skriv e-post
 * or Anslut Outlook. Everything is read through the viewer-scoped API.
 */
export function RecordEmailTab({ entity, record }: RecordTabProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [filter, setFilter] = useState<EmailFilter>('all');
  const type = entity as EmailRecordType;
  const pages = useInfiniteQuery({
    queryKey: recordEmailsKey(organization.slug, type, record.id, filter),
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) =>
      fetchRecordEmails(organization.slug, type, record.id, filter, pageParam),
    getNextPageParam: (last) => last.next_cursor,
  });
  const items = pages.data?.pages.flatMap((page) => page.items) ?? [];
  const linked = pages.data?.pages[0]?.mailbox_linked ?? false;

  function compose() {
    if (entity === 'person') openComposeDialog({ contactId: record.id });
    else if (entity === 'company') openComposeDialog({ companyId: record.id });
    else openComposeDialog({ dealId: record.id });
  }

  return (
    <div className="email-tab">
      <div
        role="group"
        aria-label={t('mail.timeline.filters.label')}
        className="email-tab__filters"
      >
        {FILTERS.map((value) => (
          <button
            key={value}
            type="button"
            className="timeline-filters__chip"
            aria-pressed={filter === value}
            onClick={() => setFilter(value)}
          >
            {t(FILTER_KEYS[value])}
          </button>
        ))}
      </div>
      {pages.isPending ? (
        <p>{t('common.loading')}</p>
      ) : pages.isError ? (
        <p className="record-page__muted">{t('mail.timeline.loadFailed')}</p>
      ) : items.length === 0 ? (
        linked ? (
          <div>
            <p className="record-page__muted">{t('mail.timeline.empty')}</p>
            {!record.deleted_at && (
              <Can permission="records.write">
                <button type="button" className="button" onClick={compose}>
                  {t('mail.timeline.write')}
                </button>
              </Can>
            )}
          </div>
        ) : (
          <div>
            <p className="record-page__muted">{t('mail.timeline.emptyNotConnected')}</p>
            <Link className="button" to={orgPath(organization.slug, '/settings/email')}>
              {t('mail.timeline.connect')}
            </Link>
          </div>
        )
      ) : (
        <ul className="email-tab__list">
          {groupThreads(items).map((group) =>
            group.kind === 'single' ? (
              <Entry key={group.item.id} item={group.item} />
            ) : (
              <Thread key={group.key} subject={group.subject} items={group.items} />
            ),
          )}
        </ul>
      )}
      {pages.hasNextPage && (
        <button
          type="button"
          className="button"
          disabled={pages.isFetchingNextPage}
          onClick={() => void pages.fetchNextPage()}
        >
          {t('mail.timeline.showMore')}
        </button>
      )}
    </div>
  );
}
