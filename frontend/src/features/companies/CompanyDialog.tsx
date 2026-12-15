import { useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type Company,
  createCompany,
  restoreCompany,
  saveCompany,
  setCompanyTag,
  useRefreshCompanies,
} from '@/api/companies';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { useDeleteWithUndo } from '@/components/records/UndoToast';
import { PersonDialog } from '@/features/people/PersonDialog';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

import { CompanyForm, type CompanySubmit } from './CompanyForm';
import { RequiredCustomFields } from '@/features/settings/fields/RequiredCustomFields';

interface CompanyDialogProps {
  /** Edit this company; none creates a new one ("Nytt företag"). */
  company?: Company;
  onClose: () => void;
  /** After a save or restore, with the company as it is now. */
  onSaved?: (company: Company) => void;
}

/**
 * "Nytt företag" and editing a company in a dialog, until the record page (#39). A new
 * company can go straight on to its first contact: "Skapa och lägg till kontaktperson"
 * saves and puts "Ny kontaktperson" in the dialog's place, with the company filled in.
 */
export function CompanyDialog(props: CompanyDialogProps) {
  const [contactFor, setContactFor] = useState<Company | null>(null);
  if (contactFor) {
    return (
      <PersonDialog
        prefill={{ company: { id: contactFor.id, name: contactFor.name, deleted: false } }}
        onClose={props.onClose}
      />
    );
  }
  return <CompanyPanel {...props} onAddContact={setContactFor} />;
}

function CompanyPanel({
  company,
  onClose,
  onSaved,
  onAddContact,
}: CompanyDialogProps & { onAddContact: (company: Company) => void }) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshCompanies();
  const deleteWithUndo = useDeleteWithUndo(() => void refresh());
  const titleId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [custom, setCustom] = useState<Record<string, unknown>>({});

  async function syncTags(saved: Company, wanted: CompanySubmit['tags']): Promise<Company> {
    const have = new Set(saved.tags.map((tag) => tag.id));
    const want = new Set(wanted.map((tag) => tag.id));
    let current = saved;
    for (const tag of wanted) {
      if (!have.has(tag.id)) {
        current = (await setCompanyTag(organization.slug, saved.id, tag.id, true)).company;
      }
    }
    for (const tag of saved.tags) {
      if (!want.has(tag.id)) {
        current = (await setCompanyTag(organization.slug, saved.id, tag.id, false)).company;
      }
    }
    return current;
  }

  async function onSubmit({
    values,
    tags,
    confirmPersonalNumber,
    acknowledgedDuplicateIds,
    thenAddContact,
  }: CompanySubmit) {
    setBusy(true);
    setError(null);
    try {
      const saved = company
        ? (
            await saveCompany(
              organization.slug,
              company.id,
              values,
              company.updated_at,
              confirmPersonalNumber,
            )
          ).company
        : (
            await createCompany(organization.slug, {
              ...values,
              custom_fields: custom,
              confirm_personal_number: confirmPersonalNumber,
              acknowledged_duplicate_ids: acknowledgedDuplicateIds,
            })
          ).company;
      const withTags = await syncTags(saved, tags);
      await refresh();
      onSaved?.(withTags);
      if (thenAddContact) onAddContact(withTags);
      else onClose();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function onRestoreCandidate(id: string) {
    setBusy(true);
    try {
      const { company: restored } = await restoreCompany(organization.slug, id);
      await refresh();
      onSaved?.(restored);
      onClose();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function onDelete() {
    if (!company) return;
    onClose();
    await deleteWithUndo({
      entityType: 'company',
      labelKey: 'entities.company',
      ids: [company.id],
    });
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
          {company ? company.name : t('companies.new')}
        </h2>
        {!company && (
          <RequiredCustomFields objectType="company" value={custom} onChange={setCustom} />
        )}
        <CompanyForm
          company={company}
          busy={busy}
          error={error}
          onSubmit={(submit) => void onSubmit(submit)}
          onCancel={onClose}
          onRestoreCandidate={(id) => void onRestoreCandidate(id)}
          onLeave={onClose}
          offerAddContact={!company}
          extraActions={
            company && (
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
