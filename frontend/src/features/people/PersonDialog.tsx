import { useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import {
  addEmail,
  createPerson,
  type EmailDraft,
  type Person,
  type PersonCompany,
  removeEmail,
  restorePerson,
  savePerson,
  setPersonTag,
  updateEmail,
  useRefreshPeople,
} from '@/api/people';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { useDeleteWithUndo } from '@/components/records/UndoToast';
// The store alone: the compose feature registers itself on record pages, which use this dialog.
import { openComposeDialog } from '@/features/mail/compose/store';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

import { PersonForm, type PersonSubmit } from './PersonForm';
import { RequiredCustomFields } from '@/features/settings/fields/RequiredCustomFields';

interface PersonDialogProps {
  person?: Person;
  prefill?: { company?: PersonCompany };
  onClose: () => void;
  /**
   * Opened to write to the new contact (**Skriv e-post** on a company without contacts):
   * the only save is "Skapa och skriv e-post".
   */
  composeOnly?: boolean;
  /** Where "Skapa och skriv e-post" goes on; the compose dialog for the contact by default. */
  onCompose?: (person: Person) => void;
}

/**
 * "Ny kontaktperson" and editing a person in a dialog, until the record page (#39). A new
 * contact can go straight on to its first email: "Skapa och skriv e-post" saves and opens
 * the compose dialog, which prepares a draft; the person still sends it themselves (R1).
 */
export function PersonDialog({
  person,
  prefill,
  onClose,
  composeOnly = false,
  onCompose,
}: PersonDialogProps) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshPeople();
  const deleteWithUndo = useDeleteWithUndo(() => void refresh());
  const titleId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [custom, setCustom] = useState<Record<string, unknown>>({});
  const slug = organization.slug;

  /** Apply the e-mail list: additions, removals, labels and the primary. */
  async function syncEmails(saved: Person, wanted: EmailDraft[]): Promise<void> {
    const keep = new Set(wanted.filter((e) => e.id).map((e) => e.id));
    for (const draft of wanted.filter((e) => !e.id)) await addEmail(slug, saved.id, draft);
    for (const entry of wanted.filter((e) => e.id)) {
      const before = saved.emails.find((e) => e.id === entry.id);
      if (before && before.label !== entry.label) {
        await updateEmail(slug, saved.id, entry.id ?? '', { label: entry.label });
      }
    }
    const primary = wanted.find((e) => e.is_primary && e.id);
    const savedPrimary = saved.emails.find((e) => e.is_primary);
    if (primary?.id && primary.id !== savedPrimary?.id) {
      await updateEmail(slug, saved.id, primary.id, { is_primary: true });
    }
    for (const entry of saved.emails) {
      if (!keep.has(entry.id)) await removeEmail(slug, saved.id, entry.id);
    }
  }

  async function syncTags(saved: Person, wanted: PersonSubmit['tags']): Promise<void> {
    const have = new Set(saved.tags.map((tag) => tag.id));
    const want = new Set(wanted.map((tag) => tag.id));
    for (const tag of wanted)
      if (!have.has(tag.id)) await setPersonTag(slug, saved.id, tag.id, true);
    for (const tag of saved.tags)
      if (!want.has(tag.id)) await setPersonTag(slug, saved.id, tag.id, false);
  }

  async function onSubmit({
    values,
    emails,
    tags,
    acknowledgedDuplicateIds,
    thenCompose,
  }: PersonSubmit) {
    setBusy(true);
    setError(null);
    try {
      let created: Person | null = null;
      if (person) {
        const { person: saved } = await savePerson(slug, person.id, values, person.updated_at);
        await syncEmails(saved, emails);
        await syncTags(saved, tags);
      } else {
        ({ person: created } = await createPerson(slug, {
          ...values,
          custom_fields: custom,
          emails: emails.map(({ email, is_primary, label }) => ({ email, is_primary, label })),
          acknowledged_duplicate_ids: acknowledgedDuplicateIds,
        }));
        await syncTags(created, tags);
      }
      await refresh();
      onClose();
      if (created && thenCompose) {
        if (onCompose) onCompose(created);
        else openComposeDialog({ contactId: created.id });
      }
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function onRestoreCandidate(id: string) {
    setBusy(true);
    try {
      await restorePerson(slug, id);
      await refresh();
      onClose();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function onDelete() {
    if (!person) return;
    onClose();
    await deleteWithUndo({ entityType: 'person', labelKey: 'entities.person', ids: [person.id] });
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
          {person ? person.display_name : t('people.new')}
        </h2>
        {!person && (
          <RequiredCustomFields objectType="person" value={custom} onChange={setCustom} />
        )}
        <PersonForm
          person={person}
          prefill={prefill}
          busy={busy}
          error={error}
          onSubmit={(submit) => void onSubmit(submit)}
          onCancel={onClose}
          onRestoreCandidate={(id) => void onRestoreCandidate(id)}
          onLeave={onClose}
          compose={person ? undefined : composeOnly ? 'only' : 'offer'}
          extraActions={
            person && (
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
