import { useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { usePeople } from '@/api/people';
import {
  previewTemplate,
  type TemplateLanguage,
  type TemplatePreviewData,
} from '@/features/mail/templates/api';
import { PRIVACY_LINK_VARIABLE } from '@/features/mail/privacyLink';
import { useOrg } from '@/org/useOrg';

export const PREVIEW_DELAY_MS = 300;

interface TemplatePreviewProps {
  subject: string;
  body: string;
  /** The template's language: the last outreach's month name (#92). */
  language?: TemplateLanguage;
  /** A follow-up template's attempt, for {uppfoljning.forsok} (#92). */
  attemptNumber?: number | null;
  /** Unknown variables from the latest preview, for the editor (Spara disabled). */
  onResult: (preview: TemplatePreviewData | null) => void;
}

/** "Välj kontakt": contacts of the active organization only (the org-scoped people API). */
function ContactPicker({ onPick }: { onPick: (id: string | null, name: string | null) => void }) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const people = usePeople(query, 0);
  const searchId = useId();
  return (
    <div className="template-preview__picker">
      <label htmlFor={searchId}>{t('mail.templates.preview.search')}</label>
      <input
        id={searchId}
        type="search"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />
      <ul aria-label={t('mail.templates.preview.contacts')}>
        {(people.data?.people ?? []).slice(0, 8).map((person) => (
          <li key={person.id}>
            <button
              type="button"
              className="link-button"
              onClick={() => onPick(person.id, person.display_name)}
            >
              {person.company
                ? t('mail.templates.preview.contactAt', {
                    name: person.display_name,
                    company: person.company.name,
                  })
                : person.display_name}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * Förhandsgranskning (#73): rendered by the server (#72) 300 ms after the last keystroke,
 * with the fictional sample contact (and a sample last outreach, #92) or a contact picked
 * from the active organization. Variables without a value are marked "saknas".
 */
export function TemplatePreview({
  subject,
  body,
  language,
  attemptNumber,
  onResult,
}: TemplatePreviewProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [contact, setContact] = useState<{ id: string; name: string } | null>(null);
  const [picking, setPicking] = useState(false);
  const [preview, setPreview] = useState<TemplatePreviewData | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      previewTemplate(organization.slug, {
        subject,
        body,
        contact_id: contact?.id,
        language,
        attempt_number: attemptNumber,
      })
        .then((data) => {
          if (cancelled) return;
          setPreview(data);
          setFailed(false);
          onResult(data);
        })
        .catch(() => {
          if (!cancelled) setFailed(true);
        });
    }, PREVIEW_DELAY_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [organization.slug, subject, body, contact, language, attemptNumber, onResult]);

  return (
    <section className="template-preview" aria-labelledby="template-preview-title">
      <div className="template-preview__header">
        <h3 id="template-preview-title">{t('mail.templates.preview.title')}</h3>
        <span className="template-preview__who">
          {contact
            ? t('mail.templates.preview.withContact', { name: contact.name })
            : t('mail.templates.preview.withSample')}
        </span>
        {contact ? (
          <button type="button" className="link-button" onClick={() => setContact(null)}>
            {t('mail.templates.preview.useSample')}
          </button>
        ) : (
          <button type="button" className="link-button" onClick={() => setPicking((open) => !open)}>
            {t('mail.templates.preview.pickContact')}
          </button>
        )}
      </div>
      {picking && !contact && (
        <ContactPicker
          onPick={(id, name) => {
            setContact(id && name ? { id, name } : null);
            setPicking(false);
          }}
        />
      )}
      {failed && <p role="alert">{t('mail.templates.preview.failed')}</p>}
      {preview && (
        <div className="template-preview__mail" data-testid="template-preview">
          <p className="template-preview__subject">
            <strong>{t('mail.templates.fields.subject')}:</strong> {preview.subject}
          </p>
          <div
            className="template-preview__body"
            // Rendered and escaped by the server (#72); never built from user input here.
            dangerouslySetInnerHTML={{ __html: preview.body_html }}
          />
          {preview.missing.length > 0 && (
            <ul
              className="template-preview__missing"
              aria-label={t('mail.templates.preview.missingTitle')}
            >
              {preview.missing.map((key) => (
                <li key={key}>
                  <code>{`{${key}}`}</code>{' '}
                  <mark>
                    {key === PRIVACY_LINK_VARIABLE
                      ? t('mail.templates.privacyLinkMissing')
                      : t('mail.templates.preview.missing')}
                  </mark>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
