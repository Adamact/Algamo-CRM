import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router';

import type { DuplicateCandidate, DuplicateReason } from '@/api/duplicates';
import { restoreRecords } from '@/api/trash';
import { entityLabel } from '@/components/records/entityLabels';
import { RestoreParentDialog } from '@/components/records/RestoreParentDialog';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { orgPath, useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';
import { intlLocale } from '@/i18n/locale';

import './duplicates.css';

const REASONS = {
  org_number: 'duplicates.reasons.org_number',
  domain: 'duplicates.reasons.domain',
  name: 'duplicates.reasons.name',
  email: 'duplicates.reasons.email',
  mobile_phone: 'duplicates.reasons.mobile_phone',
  phone: 'duplicates.reasons.phone',
} as const satisfies Record<DuplicateReason, string>;

const PATHS = { company: 'companies', person: 'people' } as const;

interface DuplicatePanelProps {
  candidates: DuplicateCandidate[];
  /** "Skapa ändå" with the shown candidates; left out when nothing may be created. */
  onCreateAnyway?: (ids: string[]) => void;
  busy?: boolean;
  /** Called before leaving the form for a candidate (closes a dialog). */
  onLeave?: () => void;
  /** "Välj" instead of "Öppna" for a live candidate (inline create in a picker). */
  onPick?: (candidate: DuplicateCandidate) => void;
}

/**
 * "Möjliga dubbletter" (#42) in the create forms. A `hard` match (same org.nr or e-mail)
 * blocks saving: the record can only be opened or restored. `strong` and `soft` ones
 * allow "Skapa ändå".
 */
export function DuplicatePanel({
  candidates,
  onCreateAnyway,
  busy,
  onLeave,
  onPick,
}: DuplicatePanelProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const navigate = useNavigate();
  const canRestore = usePermission('records.restore_own');
  const [prompt, setPrompt] = useState<{
    candidate: DuplicateCandidate;
    parentLabel: string;
    parentName: string;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [restoring, setRestoring] = useState(false);

  if (candidates.length === 0) return null;
  const hard = candidates.some((c) => c.strength === 'hard');

  function href(candidate: DuplicateCandidate) {
    return orgPath(organization.slug, `/${PATHS[candidate.entity_type]}/${candidate.id}`);
  }

  async function restore(candidate: DuplicateCandidate, parents?: boolean) {
    setRestoring(true);
    setError(null);
    try {
      const result = await restoreRecords(
        organization.slug,
        candidate.entity_type,
        [candidate.id],
        parents,
      );
      const [failure] = result.failed;
      if (failure) {
        setError(
          failure.code === 'restore_conflict'
            ? t('duplicates.restoreConflict')
            : t('errors.generic'),
        );
        return;
      }
      onLeave?.();
      void navigate(href(candidate));
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === 'needs_parent_restore') {
        const parentType = String(caught.details.parent_type ?? '');
        setPrompt({
          candidate,
          parentLabel: entityLabel(`entities.${parentType}`, 'singular', parentType),
          parentName: String(caught.details.parent_name ?? ''),
        });
        return;
      }
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setRestoring(false);
    }
  }

  function deletedOn(candidate: DuplicateCandidate) {
    const day = candidate.deleted_at
      ? new Intl.DateTimeFormat(intlLocale(), {
          dateStyle: 'medium',
          timeZone: organization.time_zone,
        }).format(new Date(candidate.deleted_at))
      : '';
    return t('duplicates.deletedOn', { date: day });
  }

  return (
    <section
      className={`duplicates${hard ? ' duplicates--hard' : ''}`}
      aria-labelledby="duplicates-title"
      role="status"
    >
      <h3 id="duplicates-title" className="duplicates__title">
        {t('duplicates.title')}
      </h3>
      {hard && <p className="duplicates__note">{t('duplicates.hardNote')}</p>}
      <ul className="duplicates__list">
        {candidates.map((candidate) => (
          <li key={candidate.id} className="duplicates__item">
            <span className="duplicates__name">
              {candidate.name ?? t('duplicates.unnamed')}
              {candidate.company?.name && (
                <span className="duplicates__company">
                  {t('duplicates.atCompany', { company: candidate.company.name })}
                </span>
              )}
            </span>
            <span className="duplicates__reasons">
              {candidate.reasons.map((reason) => t(REASONS[reason])).join(', ')}
            </span>
            {candidate.deleted ? (
              <span className="duplicates__actions">
                <span className="duplicates__deleted">{deletedOn(candidate)}</span>
                {canRestore && (
                  <button
                    type="button"
                    className="button button--small"
                    disabled={restoring || busy}
                    onClick={() => void restore(candidate)}
                  >
                    {t('duplicates.restoreAndOpen')}
                  </button>
                )}
              </span>
            ) : (
              <span className="duplicates__actions">
                {onPick ? (
                  <button
                    type="button"
                    className="button button--small"
                    disabled={busy}
                    onClick={() => onPick(candidate)}
                  >
                    {t('duplicates.pick')}
                  </button>
                ) : (
                  <Link to={href(candidate)} onClick={() => onLeave?.()}>
                    {t('duplicates.open')}
                  </Link>
                )}
              </span>
            )}
          </li>
        ))}
      </ul>
      {error && (
        <p className="duplicates__error" role="alert">
          {error}
        </p>
      )}
      {!hard && onCreateAnyway && (
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => onCreateAnyway(candidates.map((c) => c.id))}
        >
          {t('duplicates.createAnyway')}
        </button>
      )}
      {prompt && (
        <RestoreParentDialog
          parentLabel={prompt.parentLabel}
          parentName={prompt.parentName}
          onCancel={() => setPrompt(null)}
          onBoth={() => {
            const { candidate } = prompt;
            setPrompt(null);
            void restore(candidate, true);
          }}
          onOnlyThis={() => {
            const { candidate } = prompt;
            setPrompt(null);
            void restore(candidate, false);
          }}
        />
      )}
    </section>
  );
}
