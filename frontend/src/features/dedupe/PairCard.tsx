import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { PairEntity, PairReason, PairRecord } from '@/api/duplicatePairs';
import { orgPath, useOrg } from '@/org/useOrg';

const PATHS = { company: '/companies', person: '/people' } as const;

const REASON_KEYS = {
  domain: 'dedupe.reasons.domain',
  phone: 'dedupe.reasons.phone',
  linkedin_url: 'dedupe.reasons.linkedin_url',
  name: 'dedupe.reasons.name',
} as const;

export function ReasonChips({ reasons }: { reasons: PairReason[] }) {
  const { t } = useTranslation();
  return (
    <ul className="pair-card__reasons" aria-label={t('dedupe.reasonsLabel')}>
      {reasons.map((reason) => (
        <li
          key={reason.kind}
          className={reason.kind === 'name' ? 'pair-chip' : 'pair-chip pair-chip--strong'}
        >
          {reason.kind === 'name' && reason.score !== undefined
            ? t('dedupe.reasons.nameScore', { percent: Math.round(reason.score * 100) })
            : t(REASON_KEYS[reason.kind])}
        </li>
      ))}
    </ul>
  );
}

function details(entity: PairEntity, record: PairRecord): string[] {
  const parts =
    entity === 'company'
      ? [record.org_number, record.domain, record.city]
      : [record.email, record.company_name, record.job_title];
  return parts.filter((part): part is string => Boolean(part));
}

/** One side of a pair: name (linked), what identifies it, owner and when it was added. */
export function PairSide({ entity, record }: { entity: PairEntity; record: PairRecord }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  return (
    <div className="pair-card__side">
      <Link to={orgPath(organization.slug, `${PATHS[entity]}/${record.id}`)}>
        {record.name || t('dedupe.unnamed')}
      </Link>
      {details(entity, record).map((part) => (
        <span key={part} className="pair-card__detail">
          {part}
        </span>
      ))}
      <span className="pair-card__detail pair-card__muted">
        {t('dedupe.created', { date: record.created_at.slice(0, 10) })}
        {record.owner_name ? ` · ${record.owner_name}` : ''}
      </span>
    </div>
  );
}
