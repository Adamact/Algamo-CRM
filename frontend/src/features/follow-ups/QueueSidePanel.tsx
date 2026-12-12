import { useQuery } from '@tanstack/react-query';
import { useEffect, useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import {
  fetchQueueContact,
  followUpsKey,
  type QueueRecentOutreach,
  type QueueRow,
} from '@/api/followUps';
import { Can } from '@/org/Can';
import { orgPath, useOrg } from '@/org/useOrg';

import { CHANNEL_KEYS } from './LogDialogs';
import { OpenDraftButton } from './OpenDraftButton';
import { intlLocale } from '@/i18n/locale';

const TYPE_KEYS = {
  sent: 'fields.outreach_event.type.sent',
  received: 'fields.outreach_event.type.received',
  reply: 'fields.outreach_event.type.reply',
  auto_reply: 'fields.outreach_event.type.auto_reply',
  bounce: 'fields.outreach_event.type.bounce',
} as const;

interface QueueSidePanelProps {
  contactId: string;
  /** The queue row the panel was opened from, for **Öppna utkast** (#92). */
  row?: QueueRow;
  onClose: () => void;
}

/**
 * The side panel of Följ upp idag (#90): a summary of the contact, its last 3 outreach
 * events, **Öppna utkast** for the row's follow-up (#92) and **Öppna kontakt**. Escape
 * closes it (unless a dialog is open).
 */
export function QueueSidePanel({ contactId, row, onClose }: QueueSidePanelProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const headingId = useId();
  const headingRef = useRef<HTMLHeadingElement>(null);
  const recent = useQuery({
    queryKey: [...followUpsKey(slug), 'queue-contact', contactId],
    queryFn: () => fetchQueueContact(slug, contactId),
  });
  const when = new Intl.DateTimeFormat(intlLocale(), {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: organization.time_zone,
  });

  // Keyboard users land in the panel when it opens or shows another contact.
  useEffect(() => {
    headingRef.current?.focus();
  }, [contactId]);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return;
      if (document.querySelector('[role="dialog"], [role="alertdialog"]')) return;
      onClose();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const contact = recent.data?.contact;
  const outreach = recent.data?.outreach ?? [];
  const describe = (event: QueueRecentOutreach) => {
    const parts = [when.format(new Date(event.occurred_at))];
    if (event.source === 'manual' && event.type === 'sent') {
      parts.push(t('followUps.queue.panel.loggedOutreach'));
    } else if (event.source === 'manual' && event.type === 'reply') {
      parts.push(t('followUps.queue.panel.loggedReply'));
    } else if (event.type in TYPE_KEYS) {
      parts.push(t(TYPE_KEYS[event.type as keyof typeof TYPE_KEYS]));
    }
    if (event.channel && event.channel in CHANNEL_KEYS) parts.push(t(CHANNEL_KEYS[event.channel]));
    return parts.join(' · ');
  };

  return (
    <aside className="queue-panel" aria-labelledby={headingId}>
      <div className="queue-panel__header">
        <h2 id={headingId} ref={headingRef} tabIndex={-1} className="queue-panel__title">
          {contact?.name ?? t('followUps.queue.panel.label')}
        </h2>
        <button
          type="button"
          className="button"
          aria-label={t('followUps.queue.panel.close')}
          onClick={onClose}
        >
          ×
        </button>
      </div>
      {recent.isPending && <p role="status">{t('common.loading')}</p>}
      {recent.isError && <p role="alert">{t('errors.generic')}</p>}
      {contact && (
        <>
          <dl className="queue-panel__facts">
            {contact.title && (
              <>
                <dt>{t('followUps.queue.panel.jobTitle')}</dt>
                <dd>{contact.title}</dd>
              </>
            )}
            {contact.company && (
              <>
                <dt>{t('followUps.queue.panel.company')}</dt>
                <dd>
                  <Link to={orgPath(slug, `/companies/${contact.company.id}`)}>
                    {contact.company.name}
                  </Link>
                </dd>
              </>
            )}
            {contact.email && (
              <>
                <dt>{t('followUps.queue.panel.email')}</dt>
                <dd>{contact.email}</dd>
              </>
            )}
            {contact.phone && (
              <>
                <dt>{t('followUps.queue.panel.phone')}</dt>
                <dd>{contact.phone}</dd>
              </>
            )}
            {contact.status && (
              <>
                <dt>{t('followUps.queue.panel.status')}</dt>
                <dd>{contact.status}</dd>
              </>
            )}
          </dl>
          <h3 className="queue-panel__subtitle">{t('followUps.queue.panel.recent')}</h3>
          {outreach.length === 0 ? (
            <p className="queue-panel__muted">{t('followUps.queue.panel.noOutreach')}</p>
          ) : (
            <ul className="queue-panel__outreach">
              {outreach.map((event) => (
                <li key={event.id}>
                  <span>{describe(event)}</span>
                  {event.subject && <span className="queue-panel__subject">{event.subject}</span>}
                </li>
              ))}
            </ul>
          )}
          <div className="follow-ups__actions">
            {row && row.follow_up.kind !== 'final_review' && (
              <Can permission="records.write">
                <OpenDraftButton followUp={row.follow_up} draft={row.draft} />
              </Can>
            )}
            <Link className="button button--primary" to={orgPath(slug, `/people/${contact.id}`)}>
              {t('followUps.queue.panel.openContact')}
            </Link>
          </div>
        </>
      )}
    </aside>
  );
}
