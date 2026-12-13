import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import {
  type BatchSource,
  checkRecipients,
  outreachKey,
  type Recipient,
  SKIP_REASONS,
} from '@/api/outreachBatches';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { orgPath, useOrg } from '@/org/useOrg';

interface RecipientStepProps {
  source: BatchSource;
  onNext: () => void;
  onCancel: () => void;
}

/** Step 1, "Mottagare": who gets a draft and who is skipped, grouped by reason. */
export function RecipientStep({ source, onNext, onCancel }: RecipientStepProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const query = useQuery({
    queryKey: [...outreachKey(organization.slug), 'recipients', source],
    queryFn: () => checkRecipients(organization.slug, source),
    retry: false,
  });
  if (query.isPending) return <p>{t('batchOutreach.recipients.loading')}</p>;
  if (query.isError) {
    const error = query.error;
    return (
      <div className="batch-outreach__step">
        <p role="alert">{error instanceof ApiError ? errorMessage(error) : t('errors.generic')}</p>
        <div className="batch-outreach__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('batchOutreach.back')}
          </button>
        </div>
      </div>
    );
  }
  const included = query.data.recipients.filter((r) => r.skip_reason === null);
  const skipped = query.data.recipients.filter((r) => r.skip_reason !== null);
  const groups = SKIP_REASONS.map((reason) => ({
    reason,
    people: skipped.filter((r) => r.skip_reason === reason),
  })).filter((group) => group.people.length > 0);

  const link = (recipient: Recipient) => (
    <Link to={orgPath(organization.slug, `/people/${recipient.person.id}`)}>
      {recipient.person.name ?? t('batchOutreach.unnamed')}
    </Link>
  );

  return (
    <div className="batch-outreach__step">
      <p className="batch-outreach__summary">
        <strong>{t('batchOutreach.recipients.included', { count: included.length })}</strong>
        {skipped.length > 0 && (
          <span>{t('batchOutreach.recipients.skipped', { count: skipped.length })}</span>
        )}
      </p>
      {groups.map((group) => (
        <section key={group.reason} className="batch-outreach__group">
          <h3>
            {t(`fields.outreach_batch_item.skip_reason.${group.reason}`)} ({group.people.length})
          </h3>
          <ul>
            {group.people.map((recipient, index) => (
              <li key={`${recipient.person.id}-${index}`}>{link(recipient)}</li>
            ))}
          </ul>
        </section>
      ))}
      <details className="batch-outreach__included">
        <summary>{t('batchOutreach.recipients.showIncluded')}</summary>
        <ul>
          {included.map((recipient) => (
            <li key={recipient.person.id}>
              {link(recipient)} <span className="muted">{recipient.to}</span>
            </li>
          ))}
        </ul>
      </details>
      <div className="batch-outreach__actions">
        <button type="button" className="button" onClick={onCancel}>
          {t('batchOutreach.cancel')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={included.length === 0}
          onClick={onNext}
        >
          {t('batchOutreach.next')}
        </button>
      </div>
    </div>
  );
}
