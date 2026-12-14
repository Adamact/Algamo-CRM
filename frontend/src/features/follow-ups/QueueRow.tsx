import type { MouseEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { QueueRow as QueueRowData } from '@/api/followUps';
import { orgPath, useOrg } from '@/org/useOrg';

import { FollowUpActionMenu } from './FollowUpActionMenu';
import { CHANNEL_KEYS } from './LogDialogs';
import { QUEUE_ROW_ATTRIBUTE } from './useQueueKeyboard';
import { shortDay } from './useFollowUpMutations';

/** Who a row is about: the contact, else the company or the deal. */
export function queueRowName(row: QueueRowData, unnamed: string): string {
  return row.contact?.name ?? row.company?.name ?? row.deal?.name ?? unnamed;
}

/** YYYY-MM-DD of a timestamp in the organization's time zone. */
function orgDate(timestamp: string, timeZone: string): string {
  return new Intl.DateTimeFormat('sv-SE', { timeZone }).format(new Date(timestamp));
}

interface QueueRowProps {
  row: QueueRowData;
  /** Today in the organization's time zone, from the server. */
  today: string;
  maxAttempts: number;
  active: boolean;
  /** Null when the member cannot change follow-ups (no checkbox). */
  selected: boolean | null;
  onToggle: () => void;
  onOpen: () => void;
  onFocus: () => void;
}

/**
 * One follow-up in Följ upp idag (#90): who, which attempt, when last contacted, the due
 * chip, the owner, the note and the signals, with the actions of #91. Clicking the row
 * (outside its links and buttons) opens the side panel; so does **Snabbvy**.
 */
export function QueueRow({
  row,
  today,
  maxAttempts,
  active,
  selected,
  onToggle,
  onOpen,
  onFocus,
}: QueueRowProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const { follow_up: followUp, contact, company, deal, owner, last_contact: lastContact } = row;
  const name = queueRowName(row, t('followUps.queue.unnamed'));

  const quote = row.quote ?? null;
  const attempt =
    followUp.kind === 'quote_expiry' && quote
      ? t('followUps.queue.quoteExpires', { date: shortDay(quote.valid_until) })
      : followUp.kind === 'manual' || followUp.kind === 'quote_expiry'
        ? t('followUps.queue.reminder')
        : followUp.kind === 'final_review'
          ? t('followUps.queue.finalReview', { count: row.attempts ?? maxAttempts })
          : t('followUps.queue.attempt', {
              attempt: followUp.attempt_number ?? 1,
              max: maxAttempts,
            });

  const overdue = followUp.due_date < today;
  const due = overdue
    ? row.overdue_working_days > 0
      ? t('followUps.queue.overdue', { count: row.overdue_working_days })
      : t('followUps.queue.overdueNoCount')
    : followUp.due_date === today
      ? t('followUps.queue.dueToday')
      : shortDay(followUp.due_date);

  let contacted: string | null = null;
  if (lastContact) {
    const text = t('followUps.queue.lastContact', {
      date: shortDay(orgDate(lastContact.occurred_at, organization.time_zone)),
      ago:
        lastContact.working_days_ago > 0
          ? t('followUps.queue.workingDaysAgo', { count: lastContact.working_days_ago })
          : t('followUps.queue.contactedToday'),
    });
    const channel = lastContact.channel;
    contacted =
      channel && channel in CHANNEL_KEYS
        ? t('followUps.queue.lastContactChannel', { text, channel: t(CHANNEL_KEYS[channel]) })
        : text;
    // Only when MAIL's visibility rules let this member see it (#80, #384); a hidden
    // subject leaves the line as it is, with no placeholder.
    if (lastContact.subject) {
      contacted = t('followUps.queue.lastContactSubject', {
        text: contacted,
        subject: lastContact.subject,
      });
    }
  }

  const badges: { key: string; text: string; warning?: boolean }[] = [];
  if (row.draft_opened)
    badges.push({ key: 'draft', text: t('followUps.queue.badges.draftOpened') });
  if (followUp.last_signal === 'auto_reply') {
    badges.push({ key: 'auto', text: t('followUps.queue.badges.autoReply') });
  }
  if (followUp.last_signal === 'bounce') {
    badges.push({ key: 'bounce', text: t('followUps.queue.badges.bounce'), warning: true });
  }
  if (followUp.snooze_count > 0) {
    badges.push({
      key: 'snoozed',
      text: t('followUps.queue.badges.snoozed', { count: followUp.snooze_count }),
    });
  }

  function onClick(event: MouseEvent<HTMLLIElement>) {
    if (!contact) return;
    const target = event.target instanceof Element ? event.target : null;
    // A click in a row's own dialog (rendered inside the row) is not a click on the row.
    if (
      target?.closest(
        'a, button, input, select, textarea, label, [role="group"], [role="dialog"], .dialog-backdrop',
      )
    ) {
      return;
    }
    onOpen();
  }

  const classes = ['queue-row'];
  if (active) classes.push('queue-row--active');
  if (selected) classes.push('queue-row--selected');
  return (
    <li
      className={classes.join(' ')}
      {...{ [QUEUE_ROW_ATTRIBUTE]: followUp.id }}
      tabIndex={-1}
      onClick={onClick}
      onFocus={onFocus}
    >
      {selected !== null && (
        <input
          type="checkbox"
          className="queue-row__check"
          checked={selected}
          aria-label={t('followUps.queue.selectRow', { name })}
          onChange={onToggle}
        />
      )}
      <div className="queue-row__main">
        <p className="queue-row__title">
          {contact ? (
            <Link to={orgPath(slug, `/people/${contact.id}`)}>{contact.name}</Link>
          ) : (
            !company && name
          )}
          {contact && company && <span aria-hidden="true"> · </span>}
          {company && (
            <Link
              className={contact ? 'queue-row__company' : undefined}
              to={orgPath(slug, `/companies/${company.id}`)}
            >
              {company.name}
            </Link>
          )}
        </p>
        {quote && (
          <p className="queue-row__deal">
            <Link to={orgPath(slug, `/quotes?quote=${encodeURIComponent(quote.id)}`)}>
              {t('followUps.queue.quote', { number: quote.quote_number, title: quote.title })}
            </Link>
          </p>
        )}
        {quote && !contact && (
          <p className="queue-row__contacted">
            {quote.contact_deleted
              ? t('followUps.draft.contactDeleted')
              : t('followUps.draft.chooseRecipient')}
          </p>
        )}
        {deal && (
          <p className="queue-row__deal">
            <Link to={orgPath(slug, `/deals/${deal.id}`)}>
              {t('followUps.queue.deal', { name: deal.name })}
            </Link>
          </p>
        )}
        <p className="queue-row__meta">
          <span>{attempt}</span>
          <span className={overdue ? 'queue-row__due queue-row__due--overdue' : 'queue-row__due'}>
            {due}
          </span>
        </p>
        {contacted && <p className="queue-row__contacted">{contacted}</p>}
        {followUp.note && (
          <p className="queue-row__note" title={followUp.note}>
            {followUp.note}
          </p>
        )}
        {badges.length > 0 && (
          <ul className="queue-row__badges" aria-label={t('followUps.queue.badges.label')}>
            {badges.map((badge) => (
              <li
                key={badge.key}
                className={
                  badge.warning ? 'queue-row__badge queue-row__badge--warning' : 'queue-row__badge'
                }
              >
                {badge.text}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="queue-row__side">
        <span className="avatar queue-row__avatar" title={owner.name} aria-hidden="true">
          {owner.initials}
        </span>
        <span className="visually-hidden">
          {t('followUps.queue.ownerName', { name: owner.name })}
        </span>
        {contact && (
          <button
            type="button"
            className="button"
            aria-label={t('followUps.queue.previewFor', { name })}
            onClick={onOpen}
          >
            {t('followUps.queue.preview')}
          </button>
        )}
        <FollowUpActionMenu followUp={followUp} name={name} draft={row.draft} />
      </div>
    </li>
  );
}
