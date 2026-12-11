import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { removeSuppression } from '@/api/privacy';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

interface LiftSuppressionProps {
  /** The address the server refused (`details.email` of `email_suppressed`). */
  email: string;
  /** After the suppression is lifted: save the form again. */
  onLifted: () => void;
}

/**
 * An address of a person erased under GDPR (#116) can be added again only by an admin,
 * with a reason, e.g. "Personen har själv bett om att bli kund" (#112). Members see the
 * warning only; the API refuses them anyway.
 */
export function LiftSuppression({ email, onLifted }: LiftSuppressionProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canLift = usePermission('gdpr.erase');
  const reasonId = useId();
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  if (!canLift) return null;

  async function lift() {
    setBusy(true);
    setProblem(null);
    try {
      await removeSuppression(organization.slug, email, reason.trim());
      onLifted();
    } catch (caught) {
      setProblem(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="company-form__wide lift-suppression" role="group" aria-labelledby={reasonId}>
      <label htmlFor={reasonId}>{t('people.liftSuppression.reason')}</label>
      <input
        id={reasonId}
        type="text"
        maxLength={500}
        placeholder={t('people.liftSuppression.placeholder')}
        value={reason}
        onChange={(event) => setReason(event.target.value)}
      />
      <button
        type="button"
        className="button"
        disabled={busy || reason.trim().length < 3}
        onClick={() => void lift()}
      >
        {t('people.liftSuppression.action')}
      </button>
      {problem && <p role="alert">{problem}</p>}
    </div>
  );
}
