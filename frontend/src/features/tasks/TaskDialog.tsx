import { type FormEvent, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';
import { useAssignableMembers } from '@/api/members';
import type { RecordEntity } from '@/api/patchRecord';
import type { PersonCompany } from '@/api/people';
import { createTask, useRefreshTasks } from '@/api/tasks';
import { MemberPicker } from '@/components/members/MemberPicker';
import type { OwnerInfo } from '@/components/members/OwnerCell';
import { CompanyCombobox } from '@/features/people/CompanyCombobox';
import { rowName } from '@/components/record-table/cells';
import { ApiError } from '@/lib/api';
import { useSession } from '@/lib/session';
import { useOrg } from '@/org/useOrg';

import { NonWorkingDayWarning } from './NonWorkingDayWarning';
import { closeTaskDialog, type TaskContext, useTaskDialog } from './taskStore';
import './tasks.css';

type Linked = { id: string; name: string | null; deleted: boolean } | null;

/** The one Ny uppgift dialog, opened from the record tab, Uppgifter or ⌘K. */
export function TaskDialogHost() {
  const { open, prefill } = useTaskDialog();
  if (!open) return null;
  return (
    <TaskDialog
      key={prefill ? `${prefill.entity}:${prefill.record.id}` : 'global'}
      context={prefill}
      onClose={closeTaskDialog}
    />
  );
}

/**
 * Titel, Förfallodatum, Ansvarig and Beskrivning. On a record the task links it, plus the
 * contact's company or the deal's company and contact (checkboxes, on by default); from
 * elsewhere a company is chosen.
 */
export function TaskDialog({
  context,
  onClose,
}: {
  context: TaskContext | null;
  onClose: () => void;
}) {
  const dialogPanel = useRef<HTMLFormElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const { organization } = useOrg();
  const session = useSession();
  const refresh = useRefreshTasks();
  const titleId = useId();
  const nameId = useId();
  const dueId = useId();
  const descriptionId = useId();
  const me = session.data?.user;
  const [title, setTitle] = useState('');
  const [due, setDue] = useState('');
  // The non-working date the user chose to keep (Välj ändå).
  const [acceptedDue, setAcceptedDue] = useState('');
  const dueRef = useRef<HTMLInputElement>(null);
  const [description, setDescription] = useState('');
  const [assignee, setAssignee] = useState<string | null>(me?.id ?? null);
  const [company, setCompany] = useState<PersonCompany | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const assignable = useAssignableMembers();

  const extras: { key: string; entity: RecordEntity; link: NonNullable<Linked> }[] = [];
  if (context) {
    const linkedCompany = (context.record.company as Linked) ?? null;
    const contact = (context.record.primary_contact as Linked) ?? null;
    if (context.entity !== 'company' && linkedCompany && !linkedCompany.deleted) {
      extras.push({ key: 'company', entity: 'company', link: linkedCompany });
    }
    if (context.entity === 'deal' && contact && !contact.deleted) {
      extras.push({ key: 'contact', entity: 'person', link: contact });
    }
  }
  const [chosen, setChosen] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(extras.map((extra) => [extra.key, true])),
  );

  const assigneeInfo = ((): OwnerInfo | null => {
    if (!assignee) return null;
    const member = assignable.data?.find((m) => m.id === assignee);
    const name = member?.name ?? (assignee === me?.id ? me.display_name : '');
    return { id: assignee, name, active: true, readOnly: false };
  })();

  async function submit(event: FormEvent) {
    event.preventDefault();
    const links = context
      ? [
          { entity_type: context.entity, id: context.record.id },
          ...extras
            .filter((extra) => chosen[extra.key])
            .map((extra) => ({ entity_type: extra.entity, id: extra.link.id })),
        ]
      : company
        ? [{ entity_type: 'company' as const, id: company.id }]
        : [];
    if (!title.trim() || links.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      await createTask(organization.slug, {
        title: title.trim(),
        description: description.trim() || null,
        due_date: due || null,
        assignee_user_id: assignee,
        links,
      });
      await refresh();
      onClose();
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.code === 'owner_not_assignable'
          ? t('tasks.assigneeInvalid')
          : t('errors.generic'),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <form
        ref={dialogPanel}
        className="dialog tasks__dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={(event) => void submit(event)}
      >
        <h2 id={titleId} className="company-dialog__title">
          {t('tasks.new')}
        </h2>
        {context && (
          <p className="record-page__muted">{t('tasks.on', { name: rowName(context.record) })}</p>
        )}
        <label htmlFor={nameId}>{t('tasks.title')}</label>
        <input
          id={nameId}
          value={title}
          maxLength={200}
          autoFocus
          onChange={(event) => setTitle(event.target.value)}
        />
        <label htmlFor={dueId}>{t('tasks.dueDate')}</label>
        <input
          id={dueId}
          ref={dueRef}
          type="date"
          value={due}
          onChange={(event) => setDue(event.target.value)}
        />
        <NonWorkingDayWarning
          date={due}
          accepted={acceptedDue === due}
          onAccept={() => setAcceptedDue(due)}
          onChange={() => {
            setDue('');
            dueRef.current?.focus();
          }}
        />
        <MemberPicker value={assigneeInfo} onChange={setAssignee} label={t('tasks.assignee')} />
        <label htmlFor={descriptionId}>{t('tasks.description')}</label>
        <textarea
          id={descriptionId}
          rows={3}
          value={description}
          onChange={(event) => setDescription(event.target.value)}
        />
        {!context && (
          <CompanyCombobox label={t('tasks.linkCompany')} value={company} onChange={setCompany} />
        )}
        {extras.map((extra) => (
          <label key={extra.key} className="tasks__extra">
            <input
              type="checkbox"
              checked={chosen[extra.key] ?? false}
              onChange={(event) => setChosen({ ...chosen, [extra.key]: event.target.checked })}
            />{' '}
            {t('tasks.alsoLink', { name: extra.link.name ?? '' })}
          </label>
        ))}
        {error && (
          <p role="alert" className="tasks__error">
            {error}
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('tasks.cancel')}
          </button>
          <button
            type="submit"
            className="button button--primary"
            disabled={busy || !title.trim() || (!context && !company)}
          >
            {t('tasks.save')}
          </button>
        </div>
      </form>
    </div>
  );
}
