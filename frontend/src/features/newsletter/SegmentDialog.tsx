import { type FormEvent, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  createSegment,
  type NewsletterSegment,
  updateSegment,
  useRefreshEsp,
} from '@/api/newsletterEsp';
import { useViews } from '@/api/views';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

import '@/components/records/records.css';

interface SegmentDialogProps {
  /** Editing this segment; a new one when left out. */
  segment?: NewsletterSegment;
  onClose: () => void;
}

/**
 * "Nytt segment" / "Ändra segment" (#146): a name, a shared people view (#43) and "Aktiv".
 * Only shared views can be picked: a private one belongs to one member and would change
 * the list behind everyone's back (the API refuses it too). The segment holds only the
 * people in the view who may also get the newsletter, and syncs to its own ESP list.
 */
export function SegmentDialog({ segment, onClose }: SegmentDialogProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const refresh = useRefreshEsp();
  const views = useViews('person');
  const ids = useId();
  const nameRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(segment?.name ?? '');
  const [viewId, setViewId] = useState(segment?.saved_view_id ?? '');
  const [active, setActive] = useState(segment?.is_active ?? true);
  const [busy, setBusy] = useState(false);
  const shared = views.data?.filter((view) => view.visibility === 'organization') ?? [];

  // The page polls while a sync runs; a new `onClose` must not move the focus again.
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  }, [onClose]);
  useEffect(() => {
    nameRef.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') close.current();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!viewId) return;
    setBusy(true);
    try {
      const input = { name: name.trim(), saved_view_id: viewId, is_active: active };
      if (segment) {
        await updateSegment(organization.slug, segment.id, input);
      } else {
        await createSegment(organization.slug, input);
      }
      await refresh();
      toast({
        message: t(segment ? 'newsletterEsp.segments.saved' : 'newsletterEsp.segments.created'),
      });
      onClose();
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  const title = segment ? t('newsletterEsp.segments.edit') : t('newsletterEsp.segments.new');
  return (
    <div className="dialog-backdrop">
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${ids}-title`}
        aria-describedby={`${ids}-explain`}
        onSubmit={(event) => void submit(event)}
      >
        <h2 id={`${ids}-title`}>{title}</h2>
        <p id={`${ids}-explain`}>{t('newsletterEsp.segments.explain')}</p>
        <fieldset className="settings-form" disabled={busy}>
          <div className="settings-form__field">
            <label htmlFor={`${ids}-name`}>{t('newsletterEsp.segments.name')}</label>
            <input
              ref={nameRef}
              id={`${ids}-name`}
              type="text"
              required
              maxLength={100}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="settings-form__field">
            <label htmlFor={`${ids}-view`}>{t('newsletterEsp.segments.view')}</label>
            <select
              id={`${ids}-view`}
              required
              value={viewId}
              aria-describedby={`${ids}-view-help`}
              onChange={(event) => setViewId(event.target.value)}
            >
              <option value="">{t('newsletterEsp.segments.chooseView')}</option>
              {shared.map((view) => (
                <option key={view.id} value={view.id}>
                  {view.name}
                </option>
              ))}
            </select>
            <p id={`${ids}-view-help`} className="settings-form__hint">
              {views.isSuccess && shared.length === 0
                ? t('newsletterEsp.segments.noViews')
                : t('newsletterEsp.segments.viewHelp')}
            </p>
          </div>
          <label>
            <input
              type="checkbox"
              checked={active}
              onChange={(event) => setActive(event.target.checked)}
            />{' '}
            {t('newsletterEsp.segments.active')}
          </label>
        </fieldset>
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('newsletterEsp.cancel')}
          </button>
          <button type="submit" className="button button--primary" disabled={busy || !viewId}>
            {segment ? t('newsletterEsp.segments.save') : t('newsletterEsp.segments.create')}
          </button>
        </div>
      </form>
    </div>
  );
}
