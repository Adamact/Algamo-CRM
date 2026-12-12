import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';
import type { DealLink } from '@/api/deals';
import {
  addNoteLink,
  createNote,
  deleteNote,
  type Note,
  type NoteBody,
  removeNoteLink,
  saveNote,
  useNotes,
  useRefreshNotes,
} from '@/api/notes';
import type { RecordEntity } from '@/api/patchRecord';
import type { PersonCompany } from '@/api/people';
import { rowName } from '@/components/record-table/cells';
import { ContactCombobox } from '@/features/deals/ContactCombobox';
import { CompanyCombobox } from '@/features/people/CompanyCombobox';
import { useTakeRecordAction } from '@/features/record-page/recordActions';
import type { RecordTabProps } from '@/features/record-page/recordTabs';
import { RecordChip } from '@/features/record-page/RelatedList';
import { ApiError } from '@/lib/api';
import { formatDate } from '@/lib/format';
import { Can } from '@/org/Can';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

import { EMPTY_BODY, NoteEditor } from './NoteEditor';
import './notes.css';

const AUTOSAVE_MS = 2000;

type Linked = { id: string; name: string | null; deleted: boolean } | null;

/** "Anteckningar" on a record page (#40): the record's notes, newest first. */
export function NotesTab({ entity, record }: RecordTabProps) {
  const { t } = useTranslation();
  const notes = useNotes(entity, record.id);
  const [creating, setCreating] = useState(false);
  // "Ny anteckning" in ⌘K (#51).
  useTakeRecordAction('newNote', () => setCreating(true));
  const [editing, setEditing] = useState<string | null>(null);
  const [linking, setLinking] = useState<Note | null>(null);

  return (
    <div className="notes">
      {!record.deleted_at && (
        <Can permission="records.write">
          <button
            type="button"
            className="button button--primary"
            onClick={() => setCreating(true)}
          >
            {t('notes.new')}
          </button>
        </Can>
      )}
      {creating && <NewNote entity={entity} record={record} onDone={() => setCreating(false)} />}
      {notes.isPending ? (
        <p>{t('common.loading')}</p>
      ) : (notes.data ?? []).length === 0 && !creating ? (
        <p className="record-page__muted">{t('notes.empty')}</p>
      ) : (
        <ul className="notes__list">
          {(notes.data ?? []).map((note) =>
            editing === note.id ? (
              <li key={note.id}>
                <EditNote note={note} onClose={() => setEditing(null)} />
              </li>
            ) : (
              <NoteItem
                key={note.id}
                note={note}
                onEdit={() => setEditing(note.id)}
                onLinks={() => setLinking(note)}
              />
            ),
          )}
        </ul>
      )}
      {linking && <LinksDialog note={linking} onClose={() => setLinking(null)} />}
    </div>
  );
}

function NoteItem({
  note,
  onEdit,
  onLinks,
}: {
  note: Note;
  onEdit: () => void;
  onLinks: () => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshNotes();
  const canWrite = usePermission('records.write');
  const canDelete = usePermission('records.delete');
  const [open, setOpen] = useState(false);

  return (
    <li className="notes__item">
      <header className="notes__header">
        <strong>{note.title || note.preview || t('notes.untitled')}</strong>
        <span className="record-page__muted">
          {note.author ?? ''} · {formatDate(note.created_at)}
        </span>
        {(canWrite || canDelete) && (
          <div className="record-table__popover-anchor">
            <button
              type="button"
              className="button"
              aria-expanded={open}
              aria-label={t('notes.menu')}
              onClick={() => setOpen((v) => !v)}
            >
              …
            </button>
            {open && (
              <div className="record-table__popover notes__menu" role="menu">
                {canWrite && (
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setOpen(false);
                      onEdit();
                    }}
                  >
                    {t('notes.edit')}
                  </button>
                )}
                {canWrite && (
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setOpen(false);
                      onLinks();
                    }}
                  >
                    {t('notes.links')}
                  </button>
                )}
                {canDelete && (
                  <button
                    type="button"
                    role="menuitem"
                    onClick={async () => {
                      setOpen(false);
                      await deleteNote(organization.slug, note.id);
                      await refresh();
                    }}
                  >
                    {t('notes.delete')}
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </header>
      <NoteEditor value={note.body} editable={false} label={note.title ?? t('notes.note')} />
      <div className="notes__links">
        {note.links.map((link) => (
          <RecordChip
            key={link.id}
            entity={link.entity_type}
            link={{ id: link.record_id, name: link.name, deleted: link.deleted }}
          />
        ))}
      </div>
    </li>
  );
}

/** Ny anteckning: the record is linked; a contact's company and a deal's company and contact too, by default. */
function NewNote({ entity, record, onDone }: RecordTabProps & { onDone: () => void }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshNotes();
  const titleId = useId();
  const [title, setTitle] = useState('');
  const [body, setBody] = useState<NoteBody>(EMPTY_BODY);
  const [busy, setBusy] = useState(false);
  const company = (record.company as Linked) ?? null;
  const contact = (record.primary_contact as Linked) ?? null;
  const extras: { key: string; entity: RecordEntity; link: NonNullable<Linked> }[] = [];
  if (entity !== 'company' && company && !company.deleted) {
    extras.push({ key: 'company', entity: 'company', link: company });
  }
  if (entity === 'deal' && contact && !contact.deleted) {
    extras.push({ key: 'contact', entity: 'person', link: contact });
  }
  const [chosen, setChosen] = useState<Record<string, boolean>>(
    Object.fromEntries(extras.map((e) => [e.key, true])),
  );

  async function save() {
    setBusy(true);
    try {
      await createNote(organization.slug, {
        title: title.trim() || null,
        body,
        links: [
          { entity_type: entity, id: record.id },
          ...extras
            .filter((e) => chosen[e.key])
            .map((e) => ({ entity_type: e.entity, id: e.link.id })),
        ],
      });
      await refresh();
      onDone();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="notes__card">
      <label htmlFor={titleId}>{t('notes.title')}</label>
      <input id={titleId} value={title} onChange={(e) => setTitle(e.target.value)} />
      <NoteEditor value={EMPTY_BODY} onChange={setBody} label={t('notes.body')} />
      {extras.map((extra) => (
        <label key={extra.key} className="notes__extra">
          <input
            type="checkbox"
            checked={chosen[extra.key] ?? false}
            onChange={(e) => setChosen({ ...chosen, [extra.key]: e.target.checked })}
          />{' '}
          {t('notes.alsoLink', { name: extra.link.name ?? '' })}
        </label>
      ))}
      <div className="dialog__actions">
        <button type="button" className="button" onClick={onDone}>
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
      </div>
      <span className="visually-hidden">{rowName(record)}</span>
    </div>
  );
}

/** Editing with autosave 2 s after typing stops and on blur or close. */
function EditNote({ note, onClose }: { note: Note; onClose: () => void }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshNotes();
  const titleId = useId();
  const [title, setTitle] = useState(note.title ?? '');
  const body = useRef<NoteBody>(note.body);
  const version = useRef(note.updated_at);
  const dirty = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const [status, setStatus] = useState<'idle' | 'saving' | 'saved'>('idle');
  const [conflict, setConflict] = useState<string | null>(null);

  async function flush() {
    clearTimeout(timer.current);
    if (!dirty.current || conflict) return;
    dirty.current = false;
    setStatus('saving');
    try {
      const { note: saved } = await saveNote(
        organization.slug,
        note.id,
        { title: title.trim() || null, body: body.current },
        version.current,
      );
      version.current = saved.updated_at;
      setStatus('saved');
    } catch (error) {
      setStatus('idle');
      if (error instanceof ApiError && error.code === 'note_conflict') {
        // The local text stays in the editor; the user copies it and reloads.
        setConflict(typeof error.details.changed_by === 'string' ? error.details.changed_by : '');
      } else {
        dirty.current = true;
      }
    }
  }

  function changed() {
    dirty.current = true;
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), AUTOSAVE_MS);
  }

  useEffect(() => () => clearTimeout(timer.current), []);

  async function close() {
    await flush();
    await refresh();
    onClose();
  }

  return (
    <div className="notes__card">
      {conflict !== null && (
        <p className="notes__conflict" role="alert">
          {t('notes.conflict', { name: conflict })}
        </p>
      )}
      <label htmlFor={titleId}>{t('notes.title')}</label>
      <input
        id={titleId}
        value={title}
        onChange={(e) => {
          setTitle(e.target.value);
          changed();
        }}
        onBlur={() => void flush()}
      />
      <NoteEditor
        value={note.body}
        onChange={(next) => {
          body.current = next;
          changed();
        }}
        onBlur={() => void flush()}
        label={t('notes.body')}
      />
      <div className="dialog__actions">
        <span className="record-page__muted" role="status">
          {status === 'saving' ? t('notes.saving') : status === 'saved' ? t('notes.saved') : ''}
        </span>
        <button type="button" className="button" onClick={() => void close()}>
          {t('companies.close')}
        </button>
      </div>
    </div>
  );
}

/** Kopplade poster: remove links, or link another company or contact. */
function LinksDialog({ note, onClose }: { note: Note; onClose: () => void }) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshNotes();
  const titleId = useId();
  const [links, setLinks] = useState(note.links);
  const [company, setCompany] = useState<PersonCompany | null>(null);
  const [contact, setContact] = useState<DealLink | null>(null);

  async function add(entity: RecordEntity, id: string) {
    const { note: saved } = await addNoteLink(organization.slug, note.id, entity, id);
    setLinks(saved.links);
    setCompany(null);
    setContact(null);
    await refresh();
  }

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId} className="company-dialog__title">
          {t('notes.links')}
        </h2>
        <ul className="notes__link-list">
          {links.map((link) => (
            <li key={link.id}>
              <RecordChip
                entity={link.entity_type}
                link={{ id: link.record_id, name: link.name, deleted: link.deleted }}
              />
              {links.length > 1 && (
                <button
                  type="button"
                  className="button"
                  aria-label={t('notes.unlink', { name: link.name ?? '' })}
                  onClick={async () => {
                    const { note: saved } = await removeNoteLink(
                      organization.slug,
                      note.id,
                      link.id,
                    );
                    setLinks(saved.links);
                    await refresh();
                  }}
                >
                  ×
                </button>
              )}
            </li>
          ))}
        </ul>
        <CompanyCombobox
          label={t('notes.linkCompany')}
          value={company}
          onChange={(next) => (next ? void add('company', next.id) : setCompany(null))}
        />
        <ContactCombobox
          label={t('notes.linkContact')}
          value={contact}
          companyId={null}
          onChange={(next) => (next ? void add('person', next.id) : setContact(null))}
        />
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('companies.close')}
          </button>
        </div>
      </div>
    </div>
  );
}
