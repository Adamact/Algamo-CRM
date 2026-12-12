import { useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import {
  createDeal,
  type Deal,
  type DealAnswer,
  type DealLink,
  type DealValues,
  saveDeal,
  useRefreshDeals,
} from '@/api/deals';
import { useFocusTrap } from '@/lib/useFocusTrap';
import type { PersonCompany } from '@/api/people';
import { useDeleteWithUndo } from '@/components/records/UndoToast';
import { useToast } from '@/components/toast/Toast';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

import { DealForm } from './DealForm';
import { RequiredCustomFields } from '@/features/settings/fields/RequiredCustomFields';

interface DealDialogProps {
  deal?: Deal;
  /** Prefill from the company or contact record page (#39). */
  prefill?: { company?: PersonCompany; contact?: DealLink };
  onClose: () => void;
}

/** "Ny affär" and editing a deal (#37), until the record page (#39). */
export function DealDialog({ deal, prefill, onClose }: DealDialogProps) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshDeals();
  const toast = useToast();
  const deleteWithUndo = useDeleteWithUndo(() => void refresh());
  const titleId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [custom, setCustom] = useState<Record<string, unknown>>({});

  async function onSubmit(values: DealValues) {
    setBusy(true);
    setError(null);
    try {
      const answer: DealAnswer = deal
        ? await saveDeal(organization.slug, deal.id, values, deal.updated_at)
        : await createDeal(organization.slug, { ...values, custom_fields: custom });
      if (answer.warnings.includes('contact_other_company')) {
        toast({ message: t('deals.contactOtherCompany') });
      }
      await refresh();
      onClose();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function onDelete() {
    if (!deal) return;
    onClose();
    await deleteWithUndo({ entityType: 'deal', labelKey: 'entities.deal', ids: [deal.id] });
  }

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog company-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId} className="company-dialog__title">
          {deal ? deal.name : t('deals.new')}
        </h2>
        {!deal && <RequiredCustomFields objectType="deal" value={custom} onChange={setCustom} />}
        <DealForm
          deal={deal}
          prefill={prefill}
          busy={busy}
          error={error}
          onSubmit={(values) => void onSubmit(values)}
          onCancel={onClose}
          extraActions={
            deal && (
              <Can permission="records.delete">
                <button
                  type="button"
                  className="button button--danger"
                  onClick={() => void onDelete()}
                >
                  {t('companies.delete')}
                </button>
              </Can>
            )
          }
        />
      </div>
    </div>
  );
}
