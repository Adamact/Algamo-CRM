import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

import './compose/compose.css';

/** A contact's outreach at a glance (#82): never message content. */
export interface OutreachSummary {
  last_contacted_at: string | null;
  last_reply_at: string | null;
  last_bounce_at: string | null;
  last_auto_reply_at: string | null;
  /** An email to the contact bounced and they have not written since. */
  bounced: boolean;
}

export const outreachSummaryKey = (slug: string, contactId: string) =>
  ['org', slug, 'people', contactId, 'outreach'] as const;

export function fetchOutreachSummary(slug: string, contactId: string): Promise<OutreachSummary> {
  return api(orgPath(slug, `/people/${encodeURIComponent(contactId)}/outreach`));
}

/**
 * **E-postadressen studsade** on the Kontaktperson page (#82): the latest email to the
 * contact came back as undeliverable. It disappears when the contact writes again.
 */
export function BounceChip({ contactId }: { contactId: string }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const summary = useQuery({
    queryKey: outreachSummaryKey(organization.slug, contactId),
    queryFn: () => fetchOutreachSummary(organization.slug, contactId),
  });
  if (!summary.data?.bounced) return null;
  return (
    <span className="pending-drafts__chip" role="status">
      {t('mail.replies.bounced')}
    </span>
  );
}
