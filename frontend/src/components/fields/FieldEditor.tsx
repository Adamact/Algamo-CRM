import { useQueryClient } from '@tanstack/react-query';
import { type KeyboardEvent, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { setCompanyTag } from '@/api/companies';
import { type DealLink, usePipelines } from '@/api/deals';
import { useAssignableMembers } from '@/api/members';
import type { EntityField } from '@/api/meta';
import type { FieldChange, InlineEntity } from '@/api/patchRecord';
import { useRefreshRecord } from '@/api/patchRecord';
import {
  addEmail,
  type EmailDraft,
  type PersonCompany,
  removeEmail,
  setPersonTag,
  updateEmail,
} from '@/api/people';
import type { RecordRow } from '@/api/records';
import type { Tag } from '@/api/tags';
import { TagPicker } from '@/features/companies/TagPicker';
import { ContactCombobox } from '@/features/deals/ContactCombobox';
import { LostReasonDialog } from '@/features/deals/LostReasonDialog';
import { CompanyCombobox } from '@/features/people/CompanyCombobox';
import { EmailListEditor, type EmailListHandle } from '@/features/people/EmailListEditor';
import { amountInput } from '@/lib/money';
import { validateOrgNumber } from '@/lib/orgNumber';
import { useOrg } from '@/org/useOrg';

import { useSaveField } from './useSaveField';
import './fields.css';

export type EditorDone = 'cancel' | 'saved' | 'next';

/** Fields with an editor: the registry's editable ones, plus Taggar and E-post (#39). */
export function isEditableField(field: EntityField): boolean {
  if (field.name === 'tags' || field.name === 'primary_email') return true;
  return field.editable && !field.computed;
}

interface FieldEditorProps {
  entity: InlineEntity;
  field: EntityField;
  row: RecordRow;
  label: string;
  onDone: (result: EditorDone) => void;
  /**
   * Avbryt and Spara buttons under a text field: the full-screen editor on a phone
   * (#132), where there is no Enter, Tab or Esc to lean on.
   */
  showActions?: boolean;
}

type Translate = (key: string, options?: Record<string, unknown>) => string;

function initialText(field: EntityField, row: RecordRow): string {
  const raw = row[field.name];
  if (field.name === 'amount_minor' || (field.custom_key && field.editor === 'money')) {
    return amountInput((raw as number | null) ?? null);
  }
  if (field.name === 'org_number') return (row.org_number_formatted as string | null) ?? '';
  if (field.name === 'phone' || field.name === 'mobile_phone') {
    return (row[`${field.name}_display`] as string | null) ?? (raw as string | null) ?? '';
  }
  if (field.type === 'date' && typeof raw === 'string') return raw.slice(0, 10);
  return raw === null || raw === undefined ? '' : String(raw);
}

/**
 * The editor for one field of one record (#39), in a table cell or the fields panel.
 * Enter saves, Tab saves and moves on, Esc cancels. A validation error stays inline.
 */
export function FieldEditor({
  entity,
  field,
  row,
  label,
  onDone,
  showActions = false,
}: FieldEditorProps) {
  const { t } = useTranslation();
  const translate = t as unknown as Translate;
  const save = useSaveField(entity);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmPersonal, setConfirmPersonal] = useState(false);
  const [needsConfirm, setNeedsConfirm] = useState(false);

  async function commit(
    changes: FieldChange[],
    next = false,
    extra: Record<string, unknown> = {},
    optimistic = true,
  ) {
    const unchanged = changes.every(
      (c) => (c.value ?? '') === (c.expected ?? '') && c.field !== 'amount',
    );
    if (unchanged) {
      onDone(next ? 'next' : 'cancel');
      return;
    }
    setBusy(true);
    setError(null);
    const result = await save(row, changes, label, extra, optimistic);
    setBusy(false);
    if (result.ok) onDone(next ? 'next' : 'saved');
    else if (result.inline) {
      setError(result.inline);
      if (result.needsConfirmation) setNeedsConfirm(true);
    } else onDone('cancel');
  }

  const common = {
    field,
    row,
    label,
    busy,
    error,
    commit,
    onCancel: () => onDone('cancel'),
    showActions,
  };

  if (field.name === 'tags') return <TagsEditor {...common} entity={entity} onDone={onDone} />;
  if (field.name === 'primary_email') return <EmailsEditor {...common} onDone={onDone} />;
  if (field.type === 'relation') return <RelationEditor {...common} />;
  if (field.type === 'user') return <OwnerEditor {...common} />;
  if (field.type === 'select') return <SelectEditor {...common} translate={translate} />;
  if (field.type === 'boolean') return <BooleanEditor {...common} />;
  if (field.editor === 'orgnr') {
    return (
      <TextEditor
        {...common}
        validate={(text) => {
          if (!text.trim()) return null;
          const result = validateOrgNumber(text);
          if (!result.ok) {
            return translate(
              result.reason === 'checksum'
                ? 'companies.orgNumber.checksum'
                : 'companies.orgNumber.format',
            );
          }
          if (result.kind === 'personal_identity_number' && !confirmPersonal) {
            setNeedsConfirm(true);
            return translate('companies.orgNumber.personal');
          }
          return null;
        }}
        extra={confirmPersonal ? { confirm_personal_number: true } : {}}
        after={
          needsConfirm && (
            <label className="field-editor__confirm">
              <input
                type="checkbox"
                checked={confirmPersonal}
                onChange={(e) => setConfirmPersonal(e.target.checked)}
              />{' '}
              {t('companies.orgNumber.confirmPersonal')}
            </label>
          )
        }
      />
    );
  }
  return <TextEditor {...common} />;
}

interface CommonProps {
  field: EntityField;
  row: RecordRow;
  label: string;
  busy: boolean;
  error: string | null;
  commit: (
    changes: FieldChange[],
    next?: boolean,
    extra?: Record<string, unknown>,
    optimistic?: boolean,
  ) => Promise<void>;
  onCancel: () => void;
  showActions: boolean;
}

function ErrorText({ id, error }: { id: string; error: string | null }) {
  return error ? (
    <span id={id} className="field-editor__error" role="alert">
      {error}
    </span>
  ) : null;
}

function TextEditor({
  field,
  row,
  label,
  busy,
  error,
  commit,
  onCancel,
  validate,
  extra = {},
  after,
  showActions,
}: CommonProps & {
  validate?: (text: string) => string | null;
  extra?: Record<string, unknown>;
  after?: React.ReactNode;
}) {
  const id = useId();
  const [text, setText] = useState(initialText(field, row));
  const [local, setLocal] = useState<string | null>(null);
  const ref = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  useEffect(() => ref.current?.focus(), []);
  const long = field.type === 'longtext';
  const money = field.name === 'amount_minor';
  // A custom money field (#47) sends the text; the server parses it to öre.
  const customMoney = Boolean(field.custom_key) && field.editor === 'money';
  const number = field.editor === 'number';
  const date = field.type === 'date';

  function value(): unknown {
    if (!text.trim()) return null;
    if (number) return Number(text);
    return text;
  }

  function submit(next: boolean) {
    const problem = validate?.(text) ?? null;
    if (problem) {
      setLocal(problem);
      return;
    }
    setLocal(null);
    void commit(
      [
        {
          field: money ? 'amount' : field.name,
          expected: row[field.name] ?? null,
          value: value(),
        },
      ],
      next,
      extra,
      // The server formats money and phone numbers: show its answer, not the typed text.
      !money && !customMoney && field.editor !== 'phone',
    );
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      event.preventDefault();
      onCancel();
    } else if (event.key === 'Enter' && !(long && event.shiftKey)) {
      event.preventDefault();
      submit(false);
    } else if (event.key === 'Tab') {
      event.preventDefault();
      submit(true);
    }
  }

  const message = local ?? error;
  const props = {
    id,
    'aria-label': label,
    'aria-invalid': message ? true : undefined,
    'aria-describedby': message ? `${id}-error` : undefined,
    value: text,
    disabled: busy,
    onKeyDown,
  };
  return (
    <span className="field-editor">
      {long ? (
        <textarea
          {...props}
          ref={ref}
          rows={4}
          className="field-editor__popover"
          onChange={(e) => setText(e.target.value)}
        />
      ) : (
        <input
          {...props}
          ref={ref}
          type={date ? 'date' : number ? 'number' : 'text'}
          inputMode={money ? 'decimal' : undefined}
          onChange={(e) => setText(e.target.value)}
        />
      )}
      {after}
      <ErrorText id={`${id}-error`} error={message} />
      {showActions && (
        <EditorActions busy={busy} onCancel={onCancel} onSave={() => submit(false)} />
      )}
    </span>
  );
}

/** Avbryt / Spara under a text field in the full-screen editor (#132). */
function EditorActions({
  busy,
  onCancel,
  onSave,
}: {
  busy: boolean;
  onCancel: () => void;
  onSave: () => void;
}) {
  const { t } = useTranslation();
  return (
    <span className="field-editor__actions">
      <button type="button" className="button" onClick={onCancel}>
        {t('companies.cancel')}
      </button>
      <button type="button" className="button button--primary" disabled={busy} onClick={onSave}>
        {t('companies.save')}
      </button>
    </span>
  );
}

function SelectEditor({
  field,
  row,
  label,
  busy,
  error,
  commit,
  onCancel,
  translate,
}: CommonProps & { translate: Translate }) {
  const ref = useRef<HTMLSelectElement>(null);
  useEffect(() => ref.current?.focus(), []);
  const current = (row[field.name] as string | null) ?? '';
  const options = (field.options ?? []).filter((o) => o.is_active || o.value === current);
  return (
    <span className="field-editor">
      <select
        ref={ref}
        aria-label={label}
        defaultValue={current}
        disabled={busy}
        onChange={(e) =>
          void commit([
            { field: field.name, expected: current || null, value: e.target.value || null },
          ])
        }
        onKeyDown={(e) => {
          if (e.key === 'Escape') onCancel();
        }}
      >
        {field.name !== 'status' && field.name !== 'outreach_status' && <option value="">–</option>}
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label ?? (o.label_key ? translate(o.label_key) : o.value)}
          </option>
        ))}
      </select>
      <ErrorText id={`${field.name}-error`} error={error} />
    </span>
  );
}

/** Ja / Nej / empty, e.g. a custom boolean field (#47). */
function BooleanEditor({ field, row, label, busy, error, commit, onCancel }: CommonProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLSelectElement>(null);
  useEffect(() => ref.current?.focus(), []);
  const current = row[field.name];
  const value = current === true ? 'true' : current === false ? 'false' : '';
  return (
    <span className="field-editor">
      <select
        ref={ref}
        aria-label={label}
        value={value}
        disabled={busy}
        onKeyDown={(event) => {
          if (event.key === 'Escape') onCancel();
        }}
        onChange={(e) =>
          void commit([
            {
              field: field.name,
              expected: current ?? null,
              value: e.target.value === '' ? null : e.target.value === 'true',
            },
          ])
        }
      >
        <option value="">{t('timeline.emptyValue')}</option>
        <option value="true">{t('timeline.yes')}</option>
        <option value="false">{t('timeline.no')}</option>
      </select>
      <ErrorText id={`${field.name}-error`} error={error} />
    </span>
  );
}

function OwnerEditor({ field, row, label, busy, error, commit, onCancel }: CommonProps) {
  const ref = useRef<HTMLSelectElement>(null);
  useEffect(() => ref.current?.focus(), []);
  const members = useAssignableMembers();
  const current = (row[field.name] as string | null) ?? '';
  const { t } = useTranslation();
  return (
    <span className="field-editor">
      <select
        ref={ref}
        aria-label={label}
        value={current}
        disabled={busy || !members.data}
        onChange={(e) =>
          void commit(
            [{ field: field.name, expected: current || null, value: e.target.value || null }],
            false,
            {},
            false,
          )
        }
        onKeyDown={(e) => {
          if (e.key === 'Escape') onCancel();
        }}
      >
        <option value="">{t('members.picker.nobody')}</option>
        {current && !members.data?.some((m) => m.id === current) && (
          <option value={current}>
            {(row.owner as { name?: string } | null)?.name ?? current}
          </option>
        )}
        {(members.data ?? []).map((m) => (
          <option key={m.id} value={m.id}>
            {m.name}
          </option>
        ))}
      </select>
      <ErrorText id={`${field.name}-error`} error={error} />
    </span>
  );
}

function RelationEditor({ field, row, label, busy, error, commit, onCancel }: CommonProps) {
  const pipelines = usePipelines();
  const [askLost, setAskLost] = useState<string | null>(null);
  const ref = useRef<HTMLSelectElement>(null);
  useEffect(() => ref.current?.focus(), []);
  const current = (row[field.name] as string | null) ?? null;

  if (field.relation_to === 'pipeline_stage' || field.relation_to === 'pipeline') {
    const list = pipelines.data ?? [];
    const pipeline = list.find((p) => p.id === row.pipeline_id);
    const choices =
      field.relation_to === 'pipeline'
        ? list.map((p) => ({ id: p.id, name: p.name }))
        : (pipeline?.stages ?? []).map((s) => ({ id: s.id, name: s.name }));
    function choose(id: string) {
      if (field.relation_to === 'pipeline') {
        // A pipeline change needs a stage of the new pipeline in the same request.
        const stage = list.find((p) => p.id === id)?.stages.find((s) => s.category === 'open');
        void commit(
          [
            { field: 'pipeline_id', expected: row.pipeline_id, value: id },
            { field: 'stage_id', expected: row.stage_id, value: stage?.id ?? null },
          ],
          false,
          {},
          false,
        );
        return;
      }
      const stage = pipeline?.stages.find((s) => s.id === id);
      if (stage?.category === 'lost') setAskLost(id);
      else void commit([{ field: 'stage_id', expected: current, value: id }], false, {}, false);
    }
    return (
      <span className="field-editor">
        <select
          ref={ref}
          aria-label={label}
          defaultValue={current ?? ''}
          disabled={busy || !pipelines.data}
          onChange={(e) => choose(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') onCancel();
          }}
        >
          {choices.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <ErrorText id={`${field.name}-error`} error={error} />
        {askLost && (
          <LostReasonDialog
            onCancel={() => {
              setAskLost(null);
              onCancel();
            }}
            onSave={(reason) =>
              void commit(
                [
                  { field: 'stage_id', expected: current, value: askLost },
                  { field: 'lost_reason', expected: row.lost_reason ?? null, value: reason },
                ],
                false,
                {},
                false,
              )
            }
          />
        )}
      </span>
    );
  }

  const linked =
    (row[field.name === 'company_id' ? 'company' : 'primary_contact'] as DealLink | null) ?? null;
  function choose(next: PersonCompany | DealLink | null) {
    void commit(
      [{ field: field.name, expected: current, value: next?.id ?? null }],
      false,
      {},
      false,
    );
  }
  return (
    <span className="field-editor field-editor__wide">
      {field.relation_to === 'person' ? (
        <ContactCombobox
          label={label}
          value={linked}
          companyId={(row.company_id as string | null) ?? null}
          onChange={choose}
          disabled={busy}
        />
      ) : (
        <CompanyCombobox
          label={label}
          value={
            linked ? { id: linked.id, name: linked.name ?? '', deleted: linked.deleted } : null
          }
          onChange={choose}
          disabled={busy}
        />
      )}
      <button type="button" className="button" onClick={onCancel}>
        {/* Close the editor without a change. */}×
      </button>
      <ErrorText id={`${field.name}-error`} error={error} />
    </span>
  );
}

function TagsEditor({
  entity,
  row,
  label,
  onDone,
}: CommonProps & { entity: InlineEntity; onDone: (result: EditorDone) => void }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshRecord(entity);
  const before = (row.tags as Tag[] | undefined) ?? [];
  const [tags, setTags] = useState<Tag[]>(before);
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    const set = entity === 'person' ? setPersonTag : setCompanyTag;
    const have = new Set(before.map((tag) => tag.id));
    const want = new Set(tags.map((tag) => tag.id));
    for (const tag of tags)
      if (!have.has(tag.id)) await set(organization.slug, row.id, tag.id, true);
    for (const tag of before)
      if (!want.has(tag.id)) await set(organization.slug, row.id, tag.id, false);
    await refresh(row.id);
    setBusy(false);
    onDone('saved');
  }

  return (
    <span className="field-editor field-editor__popover-box">
      <TagPicker label={label} value={tags} onChange={setTags} />
      <span className="field-editor__actions">
        <button type="button" className="button" onClick={() => onDone('cancel')}>
          {t('companies.cancel')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={busy}
          onClick={() => void save()}
        >
          {t('companies.save')}
        </button>
      </span>
    </span>
  );
}

function EmailsEditor({
  row,
  error,
  onDone,
}: CommonProps & { onDone: (result: EditorDone) => void }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const refresh = useRefreshRecord('person');
  const saved = (row.emails as EmailDraft[] | undefined) ?? [];
  const [emails, setEmails] = useState<EmailDraft[]>(saved);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(error);
  const editor = useRef<EmailListHandle>(null);

  async function save() {
    // Spara takes the address still in the input along, in the same click (#350).
    const all = editor.current ? editor.current.commitPending() : emails;
    if (!all) return;
    setBusy(true);
    setProblem(null);
    const slug = organization.slug;
    try {
      const keep = new Set(all.filter((e) => e.id).map((e) => e.id));
      for (const draft of all.filter((e) => !e.id)) await addEmail(slug, row.id, draft);
      const primary = all.find((e) => e.is_primary && e.id);
      if (primary?.id && primary.id !== saved.find((e) => e.is_primary)?.id) {
        await updateEmail(slug, row.id, primary.id, { is_primary: true });
      }
      for (const entry of saved)
        if (entry.id && !keep.has(entry.id)) await removeEmail(slug, row.id, entry.id);
      await refresh(row.id);
      onDone('saved');
    } catch (caught) {
      const { inlineMessage } = await import('./useSaveField');
      const { ApiError } = await import('@/lib/api');
      setProblem(caught instanceof ApiError ? inlineMessage(caught) : t('errors.generic'));
      await queryClient.invalidateQueries({ queryKey: ['org', slug, 'record', 'person', row.id] });
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="field-editor field-editor__popover-box">
      <EmailListEditor ref={editor} value={emails} onChange={setEmails} error={problem} />
      <span className="field-editor__actions">
        <button type="button" className="button" onClick={() => onDone('cancel')}>
          {t('companies.cancel')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={busy}
          onClick={() => void save()}
        >
          {t('companies.save')}
        </button>
      </span>
    </span>
  );
}
