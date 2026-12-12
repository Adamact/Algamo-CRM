import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  createWebhook,
  deleteWebhook,
  type DeliveryStatus,
  retryWebhookDelivery,
  testWebhook,
  updateWebhook,
  useRefreshWebhooks,
  useWebhookDeliveries,
  useWebhooks,
  type WebhookDelivery,
  type WebhookEndpoint,
  type WebhookWithSecret,
} from '@/api/webhooks';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';
import { repositoryFileUrl } from '@/lib/repository';

import './settings.css';
import './inbound-forms.css';

/** How a receiver checks the signature, in the public repository. */
const WEBHOOK_DOCS_URL = repositoryFileUrl('docs/integrations/webhooks.md#verifying-a-delivery');

const STATUS_LABELS = {
  pending: 'webhooks.status.pending',
  succeeded: 'webhooks.status.succeeded',
  failed: 'webhooks.status.failed',
  dead: 'webhooks.status.dead',
} as const satisfies Record<DeliveryStatus, string>;

const GROUPS = ['company', 'person', 'deal', 'quote'] as const;
type Group = (typeof GROUPS)[number] | 'ping';

const GROUP_LABELS = {
  company: 'webhooks.eventGroups.company',
  person: 'webhooks.eventGroups.person',
  deal: 'webhooks.eventGroups.deal',
  quote: 'webhooks.eventGroups.quote',
  ping: 'webhooks.eventGroups.ping',
} as const satisfies Record<Group, string>;

const ACTION_LABELS = {
  created: 'webhooks.eventTypes.created',
  updated: 'webhooks.eventTypes.updated',
  deleted: 'webhooks.eventTypes.deleted',
  restored: 'webhooks.eventTypes.restored',
  stage_changed: 'webhooks.eventTypes.stage_changed',
  ping: 'webhooks.eventTypes.ping',
} as const;

const URL_ERRORS = {
  required: 'webhooks.urlErrors.required',
  invalid: 'webhooks.urlErrors.invalid',
  https_only: 'webhooks.urlErrors.https_only',
  port_443_only: 'webhooks.urlErrors.port_443_only',
  private_address: 'webhooks.urlErrors.private_address',
  unresolvable: 'webhooks.urlErrors.unresolvable',
} as const;

/** "Företag · Skapad" for `company.created`; an unknown type is shown as sent. */
function useEventLabel() {
  const { t } = useTranslation();
  return (type: string) => {
    if (type === 'ping') return t(ACTION_LABELS.ping);
    const [group, action] = type.split('.');
    if (!group || !(group in GROUP_LABELS) || !action || !(action in ACTION_LABELS)) return type;
    return `${t(GROUP_LABELS[group as Group])} · ${t(ACTION_LABELS[action as keyof typeof ACTION_LABELS])}`;
  };
}

function useFailure() {
  const toast = useToast();
  const { t } = useTranslation();
  return (caught: unknown) => {
    let message = t('errors.generic');
    if (caught instanceof ApiError) {
      const field = caught.details?.field;
      const reason = String(caught.details?.reason);
      if (caught.code === 'invalid_field' && field === 'url' && reason in URL_ERRORS) {
        message = t(URL_ERRORS[reason as keyof typeof URL_ERRORS]);
      } else if (caught.code === 'invalid_field' && field === 'gdpr_confirmed') {
        message = t('webhooks.gdprRequired');
      } else if (caught.code === 'not_retryable') {
        message = t('webhooks.deliveries.notRetryable');
      } else {
        message = errorMessage(caught);
      }
    }
    toast({ message });
  };
}

function useTime() {
  const { organization } = useOrg();
  const format = new Intl.DateTimeFormat(intlLocale(), {
    dateStyle: 'short',
    timeStyle: 'short',
    timeZone: organization.time_zone,
  });
  return (iso: string) => format.format(new Date(iso));
}

/**
 * Inställningar → Webhooks (#137), admins only: URLs that get a signed event when a
 * company, person, deal or quote changes; the secret (shown once), "Skicka testhändelse"
 * and the delivery log with "Försök igen". docs/integrations/webhooks.md describes the
 * receiver's side.
 */
export function WebhooksPage() {
  const { t } = useTranslation();
  const webhooks = useWebhooks();
  const [creating, setCreating] = useState(false);
  const [revealed, setRevealed] = useState<WebhookWithSecret | null>(null);
  const eventTypes = webhooks.data?.event_types ?? [];
  return (
    <>
      <PageHeader title={t('webhooks.title')} />
      <p className="settings-form__hint">{t('webhooks.intro')}</p>
      <p className="settings-form__hint">
        {t('webhooks.docs')}{' '}
        <a href={WEBHOOK_DOCS_URL} target="_blank" rel="noopener noreferrer">
          {t('webhooks.docsLink')}
        </a>
      </p>
      {revealed && <SecretReveal value={revealed} onDone={() => setRevealed(null)} />}
      {webhooks.isPending && <p>{t('common.loading')}</p>}
      {webhooks.isError && <p role="alert">{t('errors.generic')}</p>}
      {webhooks.data?.endpoints.length === 0 && !creating && <p>{t('webhooks.empty')}</p>}
      {webhooks.data?.endpoints.map((endpoint) => (
        <EndpointCard key={endpoint.id} endpoint={endpoint} eventTypes={eventTypes} />
      ))}
      {creating ? (
        <EndpointForm
          eventTypes={eventTypes}
          onCancel={() => setCreating(false)}
          onSaved={(result) => {
            setCreating(false);
            if ('secret' in result) setRevealed(result);
          }}
        />
      ) : (
        webhooks.data && (
          <p>
            <button
              type="button"
              className="button button--primary"
              onClick={() => setCreating(true)}
            >
              {t('webhooks.new')}
            </button>
          </p>
        )
      )}
    </>
  );
}

function SecretReveal({ value, onDone }: { value: WebhookWithSecret; onDone: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const id = useId();
  async function copy() {
    await navigator.clipboard.writeText(value.secret);
    toast({ message: t('webhooks.copied') });
  }
  return (
    <section className="settings-form inbound-secret" aria-labelledby={id}>
      <h2 id={id}>{t('webhooks.secret.title', { name: value.endpoint.name })}</h2>
      <p className="settings-form__warning">{t('webhooks.secret.once')}</p>
      <code className="inbound-secret__value" aria-label={t('webhooks.secret.label')}>
        {value.secret}
      </code>
      <div className="settings-form__actions">
        <button type="button" className="button" onClick={() => void copy()}>
          {t('webhooks.secret.copy')}
        </button>
        <button type="button" className="button button--primary" onClick={onDone}>
          {t('webhooks.secret.done')}
        </button>
      </div>
    </section>
  );
}

function EndpointCard({
  endpoint,
  eventTypes,
}: {
  endpoint: WebhookEndpoint;
  eventTypes: string[];
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const failed = useFailure();
  const refresh = useRefreshWebhooks();
  const eventLabel = useEventLabel();
  const [editing, setEditing] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [showLog, setShowLog] = useState(false);
  const [busy, setBusy] = useState(false);
  const titleId = useId();

  async function run(action: () => Promise<unknown>, message: string) {
    setBusy(true);
    try {
      await action();
      await refresh();
      toast({ message });
    } catch (caught) {
      failed(caught);
    } finally {
      setBusy(false);
    }
  }

  if (editing) {
    return (
      <EndpointForm
        endpoint={endpoint}
        eventTypes={eventTypes}
        onCancel={() => setEditing(false)}
        onSaved={() => setEditing(false)}
      />
    );
  }

  return (
    <section className="settings-form inbound-endpoint" aria-labelledby={titleId}>
      <h2 id={titleId}>
        {endpoint.name}
        {!endpoint.is_active && (
          <span className="inbound-endpoint__badge">{t('webhooks.inactive')}</span>
        )}
      </h2>
      {endpoint.disabled_reason === 'consecutive_failures' && (
        <p className="settings-form__warning" role="status">
          {t('webhooks.autoDisabled', { count: endpoint.consecutive_failures })}
        </p>
      )}
      {endpoint.is_active && endpoint.consecutive_failures > 0 && (
        <p className="settings-form__warning" role="status">
          {t('webhooks.failing', { count: endpoint.consecutive_failures })}
        </p>
      )}
      <dl className="inbound-endpoint__facts">
        <dt>{t('webhooks.form.url')}</dt>
        <dd>
          <code>{endpoint.url}</code>
        </dd>
        <dt>{t('webhooks.events')}</dt>
        <dd>{endpoint.event_types.map(eventLabel).join(', ')}</dd>
      </dl>
      <div className="settings-form__actions">
        <button type="button" className="button" disabled={busy} onClick={() => setEditing(true)}>
          {t('webhooks.edit')}
        </button>
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() =>
            void run(
              () => testWebhook(organization.slug, endpoint.id),
              t('webhooks.testQueued'),
            ).then(() => setShowLog(true))
          }
        >
          {t('webhooks.test')}
        </button>
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() =>
            void run(
              () =>
                updateWebhook(organization.slug, endpoint.id, { is_active: !endpoint.is_active }),
              t(endpoint.is_active ? 'webhooks.disabledToast' : 'webhooks.enabledToast'),
            )
          }
        >
          {endpoint.is_active ? t('webhooks.disable') : t('webhooks.enable')}
        </button>
        <button
          type="button"
          className="button"
          aria-expanded={showLog}
          onClick={() => setShowLog((open) => !open)}
        >
          {t('webhooks.deliveries.title')}
        </button>
        {confirmingDelete ? (
          <span>
            {t('webhooks.confirmDelete', { name: endpoint.name })}{' '}
            <button
              type="button"
              className="button button--danger"
              disabled={busy}
              onClick={() =>
                void run(() => deleteWebhook(organization.slug, endpoint.id), t('webhooks.deleted'))
              }
            >
              {t('webhooks.delete')}
            </button>{' '}
            <button type="button" className="button" onClick={() => setConfirmingDelete(false)}>
              {t('webhooks.form.cancel')}
            </button>
          </span>
        ) : (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => setConfirmingDelete(true)}
          >
            {t('webhooks.delete')}
          </button>
        )}
      </div>
      {showLog && <DeliveryLog endpointId={endpoint.id} />}
    </section>
  );
}

function EndpointForm({
  endpoint,
  eventTypes,
  onCancel,
  onSaved,
}: {
  endpoint?: WebhookEndpoint;
  eventTypes: string[];
  onCancel: () => void;
  onSaved: (result: WebhookWithSecret | { endpoint: WebhookEndpoint }) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const failed = useFailure();
  const refresh = useRefreshWebhooks();
  const ids = useId();
  const [name, setName] = useState(endpoint?.name ?? '');
  const [url, setUrl] = useState(endpoint?.url ?? 'https://');
  const [chosen, setChosen] = useState<Set<string>>(new Set(endpoint?.event_types ?? []));
  const [gdpr, setGdpr] = useState(false);
  const [busy, setBusy] = useState(false);
  const noEvents = chosen.size === 0;

  function toggle(type: string, on: boolean) {
    setChosen((current) => {
      const next = new Set(current);
      if (on) next.add(type);
      else next.delete(type);
      return next;
    });
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (noEvents) return;
    const input = {
      name: name.trim(),
      url: url.trim(),
      event_types: eventTypes.filter((type) => chosen.has(type)),
    };
    setBusy(true);
    try {
      const result = endpoint
        ? await updateWebhook(organization.slug, endpoint.id, input)
        : await createWebhook(organization.slug, { ...input, gdpr_confirmed: gdpr });
      await refresh();
      toast({ message: t(endpoint ? 'webhooks.saved' : 'webhooks.created') });
      onSaved(result);
    } catch (caught) {
      failed(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="settings-form inbound-endpoint"
      aria-label={endpoint ? t('webhooks.edit') : t('webhooks.new')}
      onSubmit={(event) => void submit(event)}
    >
      <fieldset className="settings-form" disabled={busy}>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-name`}>{t('webhooks.form.name')}</label>
          <input
            id={`${ids}-name`}
            type="text"
            required
            maxLength={100}
            placeholder={t('webhooks.form.namePlaceholder')}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </div>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-url`}>{t('webhooks.form.url')}</label>
          <input
            id={`${ids}-url`}
            type="url"
            required
            maxLength={2000}
            aria-describedby={`${ids}-url-hint`}
            value={url}
            onChange={(event) => setUrl(event.target.value)}
          />
          <p id={`${ids}-url-hint`} className="settings-form__hint">
            {t('webhooks.form.urlHint')}
          </p>
        </div>
        <fieldset className="settings-form__field">
          <legend>{t('webhooks.form.events')}</legend>
          {GROUPS.map((group) => {
            const types = eventTypes.filter((type) => type.startsWith(`${group}.`));
            if (types.length === 0) return null;
            return (
              <fieldset key={group}>
                <legend>{t(GROUP_LABELS[group])}</legend>
                {types.map((type) => {
                  const action = type.slice(group.length + 1);
                  return (
                    <label key={type} className="inbound-endpoint__check">
                      <input
                        type="checkbox"
                        value={type}
                        checked={chosen.has(type)}
                        onChange={(event) => toggle(type, event.target.checked)}
                      />{' '}
                      {action in ACTION_LABELS
                        ? t(ACTION_LABELS[action as keyof typeof ACTION_LABELS])
                        : type}
                    </label>
                  );
                })}
              </fieldset>
            );
          })}
          {noEvents && <p className="settings-form__hint">{t('webhooks.form.eventsRequired')}</p>}
        </fieldset>
        {!endpoint && (
          <label className="inbound-endpoint__check">
            <input
              type="checkbox"
              required
              checked={gdpr}
              onChange={(event) => setGdpr(event.target.checked)}
            />{' '}
            {t('webhooks.form.gdpr')}
          </label>
        )}
        <div className="settings-form__actions">
          <button
            type="submit"
            className="button button--primary"
            disabled={noEvents || (!endpoint && !gdpr)}
          >
            {endpoint ? t('webhooks.form.save') : t('webhooks.form.create')}
          </button>
          <button type="button" className="button" onClick={onCancel}>
            {t('webhooks.form.cancel')}
          </button>
        </div>
      </fieldset>
    </form>
  );
}

function DeliveryLog({ endpointId }: { endpointId: string }) {
  const { t } = useTranslation();
  const deliveries = useWebhookDeliveries(endpointId);
  if (deliveries.isPending) return <p>{t('common.loading')}</p>;
  if (deliveries.isError) return <p role="alert">{t('errors.generic')}</p>;
  if (deliveries.data.length === 0) return <p>{t('webhooks.deliveries.empty')}</p>;
  return (
    <table className="inbound-log">
      <caption className="visually-hidden">{t('webhooks.deliveries.title')}</caption>
      <thead>
        <tr>
          <th scope="col">{t('webhooks.deliveries.time')}</th>
          <th scope="col">{t('webhooks.deliveries.event')}</th>
          <th scope="col">{t('webhooks.deliveries.status')}</th>
          <th scope="col">{t('webhooks.deliveries.attempts')}</th>
          <th scope="col">{t('webhooks.deliveries.response')}</th>
          <th scope="col">
            <span className="visually-hidden">{t('webhooks.deliveries.actions')}</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {deliveries.data.map((row) => (
          <DeliveryRow key={row.id} row={row} onRetried={() => void deliveries.refetch()} />
        ))}
      </tbody>
    </table>
  );
}

function DeliveryRow({ row, onRetried }: { row: WebhookDelivery; onRetried: () => void }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const failed = useFailure();
  const time = useTime();
  const eventLabel = useEventLabel();
  const [busy, setBusy] = useState(false);

  async function retry() {
    setBusy(true);
    try {
      await retryWebhookDelivery(organization.slug, row.id);
      toast({ message: t('webhooks.deliveries.retried') });
      onRetried();
    } catch (caught) {
      failed(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr>
      <td>{time(row.created_at)}</td>
      <td>{eventLabel(row.event_type)}</td>
      <td>
        {t(STATUS_LABELS[row.status])}
        {row.status === 'failed' && row.next_attempt_at && (
          <span className="inbound-log__error">
            {' '}
            – {t('webhooks.deliveries.nextAttempt', { time: time(row.next_attempt_at) })}
          </span>
        )}
      </td>
      <td>{row.attempt}</td>
      <td>
        {row.response_status ?? ''}
        {row.response_snippet && (
          <span className="inbound-log__error">
            {row.response_status ? ' – ' : ''}
            {row.response_snippet}
          </span>
        )}
      </td>
      <td>
        {(row.status === 'failed' || row.status === 'dead') && (
          <button
            type="button"
            className="button button--small"
            disabled={busy}
            onClick={() => void retry()}
          >
            {t('webhooks.deliveries.retry')}
          </button>
        )}
      </td>
    </tr>
  );
}
