import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  dismissPair,
  type DuplicatePair,
  duplicatePairsKey,
  type PairEntity,
  revokeDismissal,
  useDismissals,
  useDuplicatePairs,
  usePairCounts,
} from '@/api/duplicatePairs';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

import { MergeDialog } from './MergeDialog';
import { PairSide, ReasonChips } from './PairCard';
import { problem } from './problem';

import './dedupe.css';

const TABS = [
  { entity: 'company', labelKey: 'dedupe.tabs.companies' },
  { entity: 'person', labelKey: 'dedupe.tabs.people' },
] as const;

/**
 * Dubbletter (#63): likely duplicate pairs across the organization, strongest first.
 * "Slå ihop" opens the merge dialog; "Inte dubbletter" hides a pair for everyone, and
 * "Visa avfärdade" lists those pairs with "Ångra".
 */
export function DuplicatesPage() {
  const { t } = useTranslation();
  const [entity, setEntity] = useState<PairEntity>('company');
  const [showDismissed, setShowDismissed] = useState(false);
  const counts = usePairCounts();

  return (
    <div className="duplicates-page">
      <PageHeader title={t('dedupe.title')} />
      <p className="duplicates-page__lead">{t('dedupe.lead')}</p>
      <div role="tablist" aria-label={t('dedupe.title')} className="duplicates-page__tabs">
        {TABS.map((tab) => (
          <button
            key={tab.entity}
            type="button"
            role="tab"
            aria-selected={entity === tab.entity}
            className={entity === tab.entity ? 'tab tab--active' : 'tab'}
            onClick={() => setEntity(tab.entity)}
          >
            {t(tab.labelKey)}
            {counts.data && <span className="tab__count">{counts.data[tab.entity]}</span>}
          </button>
        ))}
      </div>
      <label className="duplicates-page__toggle">
        <input
          type="checkbox"
          checked={showDismissed}
          onChange={(event) => setShowDismissed(event.target.checked)}
        />
        {t('dedupe.showDismissed')}
      </label>
      {showDismissed ? <DismissedList entity={entity} /> : <PairList entity={entity} />}
    </div>
  );
}

function PairList({ entity }: { entity: PairEntity }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const toast = useToast();
  const canWrite = usePermission('records.write');
  const canDelete = usePermission('records.delete');
  const pairs = useDuplicatePairs(entity);
  const [merging, setMerging] = useState<DuplicatePair | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  async function dismiss(pair: DuplicatePair) {
    const key = `${pair.a.id}:${pair.b.id}`;
    setBusy(key);
    try {
      const { dismissal } = await dismissPair(organization.slug, entity, pair.a.id, pair.b.id);
      await queryClient.invalidateQueries({ queryKey: duplicatePairsKey(organization.slug) });
      toast({
        message: t('dedupe.dismissed'),
        action: {
          label: t('dedupe.undo'),
          onClick: () => {
            void revokeDismissal(organization.slug, dismissal.id).then(() =>
              queryClient.invalidateQueries({ queryKey: duplicatePairsKey(organization.slug) }),
            );
          },
        },
      });
    } catch (error) {
      toast({ message: problem(error) });
    } finally {
      setBusy(null);
    }
  }

  if (pairs.isPending) return <p>{t('dedupe.loading')}</p>;
  if (pairs.isError) return <p role="alert">{problem(pairs.error)}</p>;
  const all = pairs.data.pages.flatMap((page) => page.pairs);
  if (all.length === 0) {
    return <p className="duplicates-page__empty">{t('dedupe.empty')}</p>;
  }
  return (
    <>
      <ul className="pair-list">
        {all.map((pair) => {
          const key = `${pair.a.id}:${pair.b.id}`;
          return (
            <li key={key} className="pair-card" data-strength={pair.strength}>
              <ReasonChips reasons={pair.reasons} />
              <div className="pair-card__sides">
                <PairSide entity={entity} record={pair.a} />
                <PairSide entity={entity} record={pair.b} />
              </div>
              {canWrite && (
                <div className="pair-card__actions">
                  {canDelete && (
                    <button
                      type="button"
                      className="button button--primary"
                      onClick={() => setMerging(pair)}
                    >
                      {t('dedupe.merge.action')}
                    </button>
                  )}
                  <button
                    type="button"
                    className="button"
                    disabled={busy === key}
                    onClick={() => void dismiss(pair)}
                  >
                    {t('dedupe.notDuplicates')}
                  </button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {pairs.hasNextPage && (
        <button
          type="button"
          className="button"
          disabled={pairs.isFetchingNextPage}
          onClick={() => void pairs.fetchNextPage()}
        >
          {t('dedupe.more')}
        </button>
      )}
      {merging && (
        <MergeDialog
          entity={entity}
          aId={merging.a.id}
          bId={merging.b.id}
          onCancel={() => setMerging(null)}
        />
      )}
    </>
  );
}

function DismissedList({ entity }: { entity: PairEntity }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const toast = useToast();
  const canWrite = usePermission('records.write');
  const dismissals = useDismissals(entity, true);

  async function revoke(id: string) {
    try {
      await revokeDismissal(organization.slug, id);
      await queryClient.invalidateQueries({ queryKey: duplicatePairsKey(organization.slug) });
    } catch (error) {
      toast({ message: problem(error) });
    }
  }

  if (dismissals.isPending) return <p>{t('dedupe.loading')}</p>;
  if (dismissals.isError) return <p role="alert">{problem(dismissals.error)}</p>;
  if (dismissals.data.length === 0) {
    return <p className="duplicates-page__empty">{t('dedupe.noDismissed')}</p>;
  }
  return (
    <ul className="pair-list">
      {dismissals.data.map((dismissal) => (
        <li key={dismissal.id} className="pair-card pair-card--dismissed">
          <p className="pair-card__muted">
            {t('dedupe.dismissedBy', {
              name: dismissal.dismissed_by_name ?? t('dedupe.someone'),
              date: dismissal.dismissed_at.slice(0, 10),
            })}
          </p>
          <div className="pair-card__sides">
            {dismissal.a && <PairSide entity={entity} record={dismissal.a} />}
            {dismissal.b && <PairSide entity={entity} record={dismissal.b} />}
          </div>
          {canWrite && (
            <div className="pair-card__actions">
              <button type="button" className="button" onClick={() => void revoke(dismissal.id)}>
                {t('dedupe.undo')}
              </button>
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}
