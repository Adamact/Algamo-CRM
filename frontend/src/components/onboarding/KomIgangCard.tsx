import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Circle } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { dismissOnboarding, fetchOnboarding, onboardingKey } from '@/api/onboarding';
import { readStorage, writeStorage } from '@/lib/storage';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

import './kom-igang.css';

/** Labels of the built-in steps (src/crm/tenant/onboarding.py); other epics' steps bring
 * their own keys, which are looked up as they come. */
const STEP_KEYS: Record<string, string> = {
  settings: 'onboarding.steps.settings',
  invite: 'onboarding.steps.invite',
};

/** "Allt klart!" is shown once per organization (in this browser), then the card hides. */
const completedKey = (slug: string) => `crm:kom-igang-klart:${slug}`;

/**
 * "Kom igång" on the start page (#29): the setup steps the caller may do, with links.
 * Members and Läsare get no steps from the API, so they never see it.
 */
export function KomIgangCard() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canDismiss = usePermission('org.settings.update');
  const queryClient = useQueryClient();
  const key = onboardingKey(organization.slug);
  // Done-states change on other pages: always ask again when the start page opens.
  const onboarding = useQuery({
    queryKey: key,
    queryFn: () => fetchOnboarding(organization.slug),
    staleTime: 0,
  });
  const [seenComplete] = useState(() => readStorage(completedKey(organization.slug)) === 'shown');
  const dismiss = useMutation({
    mutationFn: () => dismissOnboarding(organization.slug),
    onSuccess: (data) => queryClient.setQueryData(key, data),
  });

  const data = onboarding.data;
  const complete = data !== undefined && data.total > 0 && data.done === data.total;
  // Remember that "Allt klart!" has been shown; the next visit hides the card.
  useEffect(() => {
    if (complete) writeStorage(completedKey(organization.slug), 'shown');
  }, [complete, organization.slug]);

  if (!data || data.dismissed || data.total === 0) return null;
  if (complete && seenComplete) return null;

  return (
    <section className="kom-igang" aria-labelledby="kom-igang-title">
      <header className="kom-igang__header">
        <h2 id="kom-igang-title">{t('onboarding.title')}</h2>
        <span className="kom-igang__progress">
          {t('onboarding.progress', { done: data.done, total: data.total })}
        </span>
        {canDismiss && (
          <button
            type="button"
            className="button kom-igang__dismiss"
            disabled={dismiss.isPending}
            onClick={() => dismiss.mutate()}
          >
            {t('onboarding.dismiss')}
          </button>
        )}
      </header>
      {complete ? (
        <p className="kom-igang__complete" role="status">
          {t('onboarding.complete')}
        </p>
      ) : (
        <ul className="kom-igang__steps">
          {data.steps.map((step) => (
            <li key={step.id} className={step.done ? 'kom-igang__step--done' : undefined}>
              {step.done ? (
                <CheckCircle2 aria-hidden="true" size={18} />
              ) : (
                <Circle aria-hidden="true" size={18} />
              )}
              <Link to={step.href}>{t((STEP_KEYS[step.id] ?? step.label_key) as never)}</Link>
              <span className="visually-hidden">
                {step.done ? t('onboarding.done') : t('onboarding.todo')}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
