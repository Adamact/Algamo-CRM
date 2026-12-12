import { type KeyboardEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type BatchDetail, type BatchItem, updateItem } from '@/api/outreachBatches';
import { useToast } from '@/components/toast/Toast';
import { useTemplateVariables } from '@/features/mail/templates/api';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

interface PreviewStepProps {
  batch: BatchDetail;
  onBatch: (batch: BatchDetail) => void;
  onBack: (() => void) | null;
  onNext: () => void;
}

const REVIEWABLE = new Set([null, 'missing_variable', 'excluded_by_user']);

/** Step 3, "Förhandsgranska": every recipient's own email; edit or exclude one person. */
export function PreviewStep({ batch, onBatch, onBack, onNext }: PreviewStepProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const items = batch.items.filter((item) => REVIEWABLE.has(item.skip_reason));
  const [selectedId, setSelectedId] = useState(items[0]?.id ?? null);
  const [editing, setEditing] = useState<{ subject: string; body: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const labels = new Map((useTemplateVariables().data ?? []).map((v) => [v.key, v.label_sv]));
  const ids = { subject: useId(), body: useId(), list: useId() };
  const selected = items.find((item) => item.id === selectedId) ?? items[0] ?? null;
  const missing = items.filter((item) => item.skip_reason === 'missing_variable').length;
  const included = items.filter((item) => item.skip_reason !== 'excluded_by_user').length;

  function select(item: BatchItem | undefined) {
    if (!item) return;
    setSelectedId(item.id);
    setEditing(null);
    document.getElementById(`${ids.list}-${item.id}`)?.focus();
  }

  function onKeyDown(event: KeyboardEvent<HTMLUListElement>) {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    const index = items.findIndex((item) => item.id === selected?.id);
    select(items[event.key === 'ArrowDown' ? index + 1 : index - 1]);
  }

  async function change(item: BatchItem, changes: Parameters<typeof updateItem>[3]): Promise<void> {
    setBusy(true);
    try {
      const answer = await updateItem(organization.slug, batch.id, item.id, changes);
      onBatch({
        ...batch,
        counts: answer.counts,
        items: batch.items.map((other) => (other.id === item.id ? answer.item : other)),
      });
      setEditing(null);
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="batch-outreach__step">
      <div className="batch-outreach__preview">
        <ul
          className="batch-outreach__list"
          aria-label={t('batchOutreach.preview.recipients')}
          onKeyDown={onKeyDown}
        >
          {items.map((item) => (
            <li key={item.id}>
              <button
                id={`${ids.list}-${item.id}`}
                type="button"
                aria-current={item.id === selected?.id ? 'true' : undefined}
                className={item.skip_reason === 'excluded_by_user' ? 'is-excluded' : undefined}
                onClick={() => select(item)}
              >
                <span>{item.person.name ?? t('batchOutreach.unnamed')}</span>
                {item.skip_reason === 'missing_variable' && (
                  <span className="batch-outreach__flag">
                    {t('batchOutreach.preview.needsFix')}
                  </span>
                )}
                {item.skip_reason === 'excluded_by_user' && (
                  <span className="muted">{t('batchOutreach.preview.excluded')}</span>
                )}
              </button>
            </li>
          ))}
        </ul>
        {selected && (
          <article className="batch-outreach__email" aria-label={t('batchOutreach.preview.email')}>
            <dl>
              <dt>{t('batchOutreach.preview.to')}</dt>
              <dd>{selected.to}</dd>
            </dl>
            {selected.missing.map((key) => (
              <p key={key} className="batch-outreach__flag" role="status">
                {t('batchOutreach.preview.missing', { variable: labels.get(key) ?? key })}
              </p>
            ))}
            {editing ? (
              <>
                <label htmlFor={ids.subject}>{t('batchOutreach.preview.subject')}</label>
                <input
                  id={ids.subject}
                  value={editing.subject}
                  maxLength={255}
                  onChange={(event) => setEditing({ ...editing, subject: event.target.value })}
                />
                <label htmlFor={ids.body}>{t('batchOutreach.preview.body')}</label>
                <textarea
                  id={ids.body}
                  rows={12}
                  value={editing.body}
                  maxLength={20000}
                  onChange={(event) => setEditing({ ...editing, body: event.target.value })}
                />
                <div className="batch-outreach__actions">
                  <button type="button" className="button" onClick={() => setEditing(null)}>
                    {t('batchOutreach.cancel')}
                  </button>
                  <button
                    type="button"
                    className="button button--primary"
                    disabled={busy || !editing.subject.trim() || !editing.body.trim()}
                    onClick={() =>
                      void change(selected, {
                        subject_override: editing.subject,
                        body_override: editing.body,
                      })
                    }
                  >
                    {t('batchOutreach.preview.save')}
                  </button>
                </div>
              </>
            ) : (
              <>
                <dl>
                  <dt>{t('batchOutreach.preview.subject')}</dt>
                  <dd>{selected.subject}</dd>
                </dl>
                <div className="batch-outreach__body">{selected.body_text}</div>
                <div className="batch-outreach__actions">
                  {selected.skip_reason !== 'excluded_by_user' && (
                    <button
                      type="button"
                      className="button"
                      disabled={busy}
                      onClick={() =>
                        setEditing({
                          subject: selected.subject ?? '',
                          body: selected.body_text ?? '',
                        })
                      }
                    >
                      {t('batchOutreach.preview.edit')}
                    </button>
                  )}
                  <button
                    type="button"
                    className="button"
                    disabled={busy}
                    onClick={() =>
                      void change(selected, {
                        excluded: selected.skip_reason !== 'excluded_by_user',
                      })
                    }
                  >
                    {selected.skip_reason === 'excluded_by_user'
                      ? t('batchOutreach.preview.include')
                      : t('batchOutreach.preview.exclude')}
                  </button>
                </div>
              </>
            )}
          </article>
        )}
      </div>
      {missing > 0 && <p role="alert">{t('batchOutreach.preview.blocked', { count: missing })}</p>}
      <div className="batch-outreach__actions">
        {onBack && (
          <button type="button" className="button" onClick={onBack}>
            {t('batchOutreach.back')}
          </button>
        )}
        <button
          type="button"
          className="button button--primary"
          disabled={missing > 0 || included === 0 || busy}
          onClick={onNext}
        >
          {t('batchOutreach.next')}
        </button>
      </div>
    </div>
  );
}
