import { AlertTriangle } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { initials } from '@/components/shell/Avatar';

import './member-picker.css';

/** What a record says about its owner; `active`/`readOnly` describe their membership now. */
export interface OwnerInfo {
  id: string;
  name: string;
  /** False when the membership is deactivated. */
  active: boolean;
  /** True for a Läsare, who cannot edit the record. */
  readOnly: boolean;
}

/**
 * The owner (Ansvarig) for display. An owner who can no longer work with the record shows
 * "(inaktiv)" or "(Läsare)" with a warning: the responsibility should be handed over.
 */
export function OwnerCell({ owner }: { owner: OwnerInfo | null }) {
  const { t } = useTranslation();
  if (!owner) return <span className="owner owner--empty">{t('members.picker.nobody')}</span>;
  const problem = !owner.active
    ? t('members.picker.inactiveName', { name: owner.name })
    : owner.readOnly
      ? t('members.picker.readerName', { name: owner.name })
      : null;
  return (
    <span className="owner">
      <span className="owner__avatar" aria-hidden="true">
        {initials(owner.name)}
      </span>
      <span className="owner__name">{problem ?? owner.name}</span>
      {problem && (
        <span className="owner__warning" title={t('members.picker.handOver')}>
          <AlertTriangle aria-hidden="true" size={14} />
          <span className="visually-hidden">{t('members.picker.handOver')}</span>
        </span>
      )}
    </span>
  );
}
