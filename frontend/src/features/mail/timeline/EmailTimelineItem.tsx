import { useQuery } from '@tanstack/react-query';
import { ArrowDownLeft, ArrowUpRight, FilePen } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { recordUrl } from '@/api/patchRecord';
import type { TimelineRendererProps } from '@/components/timeline/renderers';
import { TimelineRow } from '@/components/timeline/TimelineItem';
import {
  fetchEmailMessage,
  type EmailDraftItem,
  type EmailItem,
  type EmailMessageItem,
  type EmailParticipant,
} from '@/features/mail/api';
import { orgPath, useOrg } from '@/org/useOrg';

import './email-timeline.css';

const SENTENCE_KEYS = {
  sent: 'mail.timeline.sent',
  received: 'mail.timeline.received',
  reply: 'mail.timeline.reply',
  auto_reply: 'mail.timeline.autoReply',
  bounce: 'mail.timeline.bounce',
  draft: 'mail.timeline.draft',
} as const satisfies Record<EmailItem['event'], string>;

const DRAFT_STATUS_KEYS = {
  not_sent_yet: 'mail.timeline.draftStatus.not_sent_yet',
  sent: 'mail.timeline.draftStatus.sent',
  not_sent: 'mail.timeline.draftStatus.not_sent',
  deleted: 'mail.timeline.draftStatus.deleted',
} as const satisfies Record<EmailDraftItem['status'], string>;

/**
 * The sentence of an email item: "E-post skickad", "Svar mottaget", "Utkast skapat" …,
 * and "Utkast öppnat i Gmail" for a Gmail compose window (#124), which is never "skickad"
 * until the member says so.
 */
export function useEmailSentence(item: EmailItem): string {
  const { t } = useTranslation();
  if (item.type === 'draft' && item.open_method === 'gmail') return t('mail.timeline.draftGmail');
  return t(SENTENCE_KEYS[item.event]);
}

function Participant({ person }: { person: EmailParticipant | string }) {
  const { organization } = useOrg();
  if (typeof person === 'string') return <span className="email-item__chip">{person}</span>;
  const label = person.contact_name || person.name || person.address;
  if (person.contact_id) {
    return (
      <Link
        className="email-item__chip"
        to={recordUrl(organization.slug, 'person', person.contact_id)}
        title={person.address}
      >
        {label}
      </Link>
    );
  }
  return (
    <span className="email-item__chip" title={person.address}>
      {label}
    </span>
  );
}

function Parties({
  from,
  to,
}: {
  from: EmailParticipant | string | null;
  to: (EmailParticipant | string)[];
}) {
  const { t } = useTranslation();
  return (
    <p className="email-item__parties">
      {from && (
        <>
          <span className="email-item__label">{t('mail.timeline.from')}</span>
          <Participant person={from} />
        </>
      )}
      {to.length > 0 && (
        <>
          <span aria-hidden="true">→</span>
          <span className="email-item__label">{t('mail.timeline.to')}</span>
          {to.map((person) => (
            <Participant
              key={typeof person === 'string' ? person : `${person.role}:${person.address}`}
              person={person}
            />
          ))}
        </>
      )}
    </p>
  );
}

/** "Visa hela meddelandet": the body as plain text with its line breaks, never HTML. */
function FullMessage({ messageId }: { messageId: string }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const full = useQuery({
    queryKey: ['org', organization.slug, 'email-message', messageId],
    queryFn: () => fetchEmailMessage(organization.slug, messageId),
  });
  if (full.isPending) return <p className="email-item__muted">{t('mail.timeline.loadingFull')}</p>;
  if (full.isError) return <p className="email-item__muted">{t('mail.timeline.loadFailed')}</p>;
  return <div className="email-item__body">{full.data.message.body_text ?? ''}</div>;
}

function MessageDetails({ item }: { item: EmailMessageItem }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const subject =
    item.subject ??
    (item.redacted === 'subject_and_body'
      ? t('mail.timeline.subjectHidden')
      : t('mail.timeline.noSubject'));
  const hidden = item.redacted !== null;
  return (
    <div className={item.event === 'reply' ? 'email-item email-item--reply' : 'email-item'}>
      <Parties from={item.from} to={[...item.to, ...item.cc]} />
      <p
        className={
          item.subject === null ? 'email-item__subject email-item__muted' : 'email-item__subject'
        }
      >
        {item.direction === 'outbound' ? (
          <ArrowUpRight aria-hidden="true" size={14} />
        ) : (
          <ArrowDownLeft aria-hidden="true" size={14} />
        )}{' '}
        {subject}
      </p>
      {hidden ? (
        <p className="email-item__muted">
          {item.shared_by_name
            ? t('mail.timeline.contentHidden', { name: item.shared_by_name })
            : t('mail.timeline.contentHiddenNoName')}
        </p>
      ) : (
        item.body_preview && <p className="email-item__preview">{item.body_preview}</p>
      )}
      <div className="email-item__actions">
        {!hidden && (
          <button type="button" className="button button--link" onClick={() => setOpen(!open)}>
            {open ? t('mail.timeline.hideFull') : t('mail.timeline.showFull')}
          </button>
        )}
        {item.has_attachments && (
          <span className="email-item__muted">{t('mail.timeline.attachments')}</span>
        )}
        {item.web_link && (
          <a href={item.web_link} target="_blank" rel="noopener noreferrer">
            {t('mail.timeline.openInOutlook')}
          </a>
        )}
      </div>
      {open && <FullMessage messageId={item.id} />}
    </div>
  );
}

function DraftDetails({ item }: { item: EmailDraftItem }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  return (
    <div className="email-item">
      <Parties from={null} to={item.to} />
      <p className="email-item__subject">
        <FilePen aria-hidden="true" size={14} /> {item.subject}{' '}
        <span className={`email-item__status email-item__status--${item.status}`}>
          {t(DRAFT_STATUS_KEYS[item.status])}
        </span>
        {item.batch && (
          <>
            {' '}
            <Link
              className="email-item__batch"
              to={orgPath(organization.slug, `/utskick/${item.batch.id}`)}
            >
              {t('mail.timeline.batch', { name: item.batch.name })}
            </Link>
          </>
        )}
      </p>
      {item.dnc_override_reason && (
        <p className="email-item__override">
          {t('mail.timeline.dncOverride', { reason: item.dnc_override_reason })}
        </p>
      )}
    </div>
  );
}

/** The body of an email item, on the timeline and in the E-post tab. */
export function EmailDetails({ item }: { item: EmailItem }) {
  return item.type === 'draft' ? <DraftDetails item={item} /> : <MessageDetails item={item} />;
}

/** Timeline kind `email` (#80): synced messages and prepared drafts on the record. */
export function EmailTimelineItem({ item, context }: TimelineRendererProps) {
  const email = item.payload as unknown as EmailItem;
  const sentence = useEmailSentence(email);
  return (
    <TimelineRow
      item={item}
      context={context}
      sentence={sentence}
      details={<EmailDetails item={email} />}
    />
  );
}
