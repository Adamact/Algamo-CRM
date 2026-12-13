import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { recordUrl } from '@/api/patchRecord';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDateTime } from '@/lib/format';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

import { type StageSuggestion, useDecideSuggestion, useStageSuggestions } from './suggestions';

import './suggestions.css';

interface SuggestionRowProps {
  suggestion: StageSuggestion;
  /** In "Följ upp idag": link the deal's name. */
  showDeal?: boolean;
}

/** "Möte bokat {datum} med {namn}. Flytta affären till Möte bokat?" [Flytta] [Ignorera]. */
export function SuggestionRow({ suggestion, showDeal = false }: SuggestionRowProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const decide = useDecideSuggestion();

  async function run(action: 'accept' | 'dismiss') {
    try {
      const result = await decide.mutateAsync({ id: suggestion.id, action });
      if (action === 'accept') {
        toast({
          message:
            result.status === 'expired'
              ? t('meetings.suggestions.alreadyMoved')
              : t('meetings.suggestions.moved', { stage: suggestion.stage.name }),
        });
      }
    } catch (error) {
      toast({ message: error instanceof ApiError ? errorMessage(error) : t('errors.generic') });
    }
  }

  const notice = suggestion.kind === 'cancelled';
  const contact = suggestion.contact?.name;
  const params = {
    date: formatDateTime(suggestion.meeting_starts_at),
    contact,
    stage: suggestion.stage.name,
  };
  let text: string;
  if (notice) {
    text = contact
      ? t('meetings.suggestions.cancelled', params)
      : t('meetings.suggestions.cancelledNoContact', params);
  } else {
    text = contact
      ? t('meetings.suggestions.question', params)
      : t('meetings.suggestions.questionNoContact', params);
  }
  return (
    <div className="stage-suggestion" role="status">
      <span className="stage-suggestion__text">
        {showDeal && (
          <>
            <Link to={recordUrl(organization.slug, 'deal', suggestion.deal.id)}>
              {suggestion.deal.name}
            </Link>
            {': '}
          </>
        )}
        {text}
      </span>
      <Can permission="records.write">
        <span className="stage-suggestion__actions">
          {notice ? (
            <button
              type="button"
              className="button"
              disabled={decide.isPending}
              onClick={() => void run('dismiss')}
            >
              {t('meetings.suggestions.ok')}
            </button>
          ) : (
            <>
              <button
                type="button"
                className="button button--primary"
                disabled={decide.isPending}
                onClick={() => void run('accept')}
              >
                {t('meetings.suggestions.move')}
              </button>
              <button
                type="button"
                className="button"
                disabled={decide.isPending}
                onClick={() => void run('dismiss')}
              >
                {t('meetings.suggestions.dismiss')}
              </button>
            </>
          )}
        </span>
      </Can>
    </div>
  );
}

/** At the top of an Affär: its open suggestions and notices from the calendar. */
export function StageSuggestionBanner({ dealId }: { dealId: string }) {
  const { data } = useStageSuggestions(dealId);
  if (!data?.length) return null;
  return (
    <div className="stage-suggestions">
      {data.map((suggestion) => (
        <SuggestionRow key={suggestion.id} suggestion={suggestion} />
      ))}
    </div>
  );
}

/** "Förslag" at the top of "Följ upp idag"; hidden when there are none. */
export function SuggestionQueueSection() {
  const { t } = useTranslation();
  const headingId = useId();
  const { data } = useStageSuggestions();
  if (!data?.length) return null;
  return (
    <section className="queue-section queue-section--suggestions" aria-labelledby={headingId}>
      <div className="queue-section__header">
        <h2 id={headingId} className="queue-section__title">
          {t('meetings.suggestions.title')}{' '}
          <span className="queue-section__count">{data.length}</span>
        </h2>
      </div>
      <div className="stage-suggestions">
        {data.map((suggestion) => (
          <SuggestionRow key={suggestion.id} suggestion={suggestion} showDeal />
        ))}
      </div>
    </section>
  );
}
