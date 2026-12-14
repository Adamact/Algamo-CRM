import { useMutation, useQuery } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import {
  approveConsent,
  type ConsentDetails,
  denyConsent,
  fetchConsent,
  WRITE_SCOPE,
} from '@/api/claudeConnector';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import './settings/claude.css';

const REQUEST_TOKEN = /^mcpreq_[A-Za-z0-9_-]{43}$/;

function messageOf(error: unknown, fallback: string): string {
  return error instanceof ApiError ? errorMessage(error) : fallback;
}

/** Leaves the CRM for Claude's own callback (an allowlisted https URL from the API). */
function leaveFor(url: string) {
  window.location.assign(url);
}

/**
 * /connect/claude?request=… (#391): Claude's authorization request waits here for the
 * signed-in member, who picks the organization, decides whether Claude may change records
 * there too (where an admin allows changes and the member's role may write), and allows or
 * cancels.
 */
export function ClaudeConsentPage() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const raw = params.get('request') ?? '';
  const request = REQUEST_TOKEN.test(raw) ? raw : null;
  const details = useQuery({
    queryKey: ['claude-consent', request],
    queryFn: () => fetchConsent(request ?? ''),
    enabled: request !== null,
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
  });
  useDocumentTitle(
    t('claudeConnector.consent.title', { client: details.data?.client_name ?? 'Claude' }),
  );

  let body;
  if (request === null) {
    body = <p role="alert">{t('claudeConnector.consent.gone')}</p>;
  } else if (details.isPending) {
    body = <RouteSkeleton />;
  } else if (details.isError) {
    body = <p role="alert">{messageOf(details.error, t('errors.generic'))}</p>;
  } else {
    body = <ConsentForm request={request} details={details.data} />;
  }
  return <main className="claude-consent">{body}</main>;
}

function ConsentForm({ request, details }: { request: string; details: ConsentDetails }) {
  const { t } = useTranslation();
  const client = details.client_name || 'Claude';
  const enabled = details.organizations.filter((org) => org.enabled);
  const [organizationId, setOrganizationId] = useState<string | null>(
    enabled.length === 1 ? (enabled[0]?.id ?? null) : null,
  );
  const [leaving, setLeaving] = useState(false);
  const [allowWrite, setAllowWrite] = useState(true);
  const asksWrite = details.scopes.includes(WRITE_SCOPE);
  const selected = details.organizations.find((org) => org.id === organizationId);
  const writeAvailable = asksWrite && Boolean(selected?.write_available);

  const approve = useMutation({
    mutationFn: ({ orgId, write }: { orgId: string; write: boolean }) =>
      approveConsent(request, orgId, write),
    onSuccess: ({ redirect_url }) => {
      setLeaving(true);
      leaveFor(redirect_url);
    },
  });
  const deny = useMutation({
    mutationFn: () => denyConsent(request),
    onSuccess: ({ redirect_url }) => {
      setLeaving(true);
      leaveFor(redirect_url);
    },
  });
  const pending = approve.isPending || deny.isPending || leaving;
  const error = approve.error ?? deny.error;

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (organizationId) {
      approve.mutate({ orgId: organizationId, write: writeAvailable && allowWrite });
    }
  }

  return (
    <form onSubmit={onSubmit}>
      <h1>{t('claudeConnector.consent.title', { client })}</h1>
      <p>{t('claudeConnector.consent.lead', { client })}</p>
      <p>{t('claudeConnector.consent.limits', { client })}</p>
      <p className="claude-consent__muted">{t('claudeConnector.consent.processor', { client })}</p>

      {details.organizations.length > 0 && (
        <fieldset disabled={pending}>
          <legend>{t('claudeConnector.consent.organization')}</legend>
          {details.organizations.map((org) => (
            <label key={org.id} className="claude-consent__org">
              <input
                type="radio"
                name="organization"
                value={org.id}
                checked={organizationId === org.id}
                disabled={!org.enabled}
                onChange={() => setOrganizationId(org.id)}
              />
              <span>{org.name}</span>
              {!org.enabled && (
                <span className="claude-consent__muted">
                  ({t('claudeConnector.consent.notEnabled')})
                </span>
              )}
            </label>
          ))}
        </fieldset>
      )}
      {asksWrite &&
        selected &&
        (writeAvailable ? (
          <label className="claude-consent__write">
            <input
              type="checkbox"
              checked={allowWrite}
              disabled={pending}
              onChange={(event) => setAllowWrite(event.target.checked)}
            />
            <span>
              {t('claudeConnector.consent.writeLabel', { client })}
              <span className="claude-consent__muted">
                {' '}
                {t('claudeConnector.consent.writeHint', { client })}
              </span>
            </span>
          </label>
        ) : (
          <p className="claude-consent__muted" role="status">
            {t('claudeConnector.consent.writeUnavailable', { client })}
          </p>
        ))}
      {!asksWrite && selected?.write_available && (
        <p className="claude-consent__muted" role="status">
          {t('claudeConnector.consent.readRequested', { client })}
        </p>
      )}
      {enabled.length === 0 && <p role="status">{t('claudeConnector.consent.noOrganizations')}</p>}
      {details.redirect_host && (
        <p className="claude-consent__muted">
          {t('claudeConnector.consent.redirect', { host: details.redirect_host })}
        </p>
      )}
      {error && (
        <p className="settings-form__error" role="alert">
          {messageOf(error, t('errors.generic'))}
        </p>
      )}
      {leaving ? (
        <p role="status">{t('claudeConnector.consent.redirecting', { client })}</p>
      ) : (
        <div className="settings-form__actions">
          <button
            type="submit"
            className="button button--primary"
            disabled={pending || organizationId === null}
          >
            {t('claudeConnector.consent.allow')}
          </button>
          <button type="button" className="button" disabled={pending} onClick={() => deny.mutate()}>
            {t('claudeConnector.consent.cancel')}
          </button>
        </div>
      )}
    </form>
  );
}
