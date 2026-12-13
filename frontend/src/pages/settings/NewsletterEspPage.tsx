import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  deleteSegment,
  disconnectEsp,
  type EspConnection,
  type EspConnectionInput,
  type NewsletterSegment,
  registerEspWebhook,
  saveEspConnection,
  testEsp,
  useEspOverview,
  useRefreshEsp,
  useSetEspOverview,
} from '@/api/newsletterEsp';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { ConfirmMailDialog } from '@/features/mail/settings/ConfirmMailDialog';
import { EspStatusCard, failureText, useFormatTime } from '@/features/newsletter/EspStatusCard';
import { SegmentDialog } from '@/features/newsletter/SegmentDialog';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

import './settings.css';
import './newsletter-esp.css';

/** Where an admin writes and sends the newsletter, per provider. */
const DASHBOARDS: Record<string, string> = { brevo: 'https://app.brevo.com/' };
const DEFAULT_LIST = 'Alla mottagare';

function useFailure() {
  const toast = useToast();
  const { t } = useTranslation();
  return (caught: unknown) =>
    toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
}

/**
 * Inställningar → Nyhetsbrev → E-posttjänst (#146), admins only: the organization's own
 * ESP account (#141), its webhook (#142), the segments and the sync status. The CRM never
 * sends a newsletter (R1): the page says so, and nothing on it sends anything. The API
 * key is write-only: it lives in the form's state until it is sent, and only the server's
 * masked hint is ever shown or cached. docs/newsletter/esp-sync.md has the details.
 */
export function NewsletterEspPage() {
  const { t } = useTranslation();
  const overview = useEspOverview();
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const connection = overview.data?.connection ?? null;

  return (
    <>
      <PageHeader title={t('newsletterEsp.title')} />
      <p className="esp-banner" role="note">
        {t('newsletterEsp.banner')}
      </p>
      {note && (
        <p className="settings-form__hint" role="status">
          {note}
        </p>
      )}
      {overview.isPending && <p>{t('common.loading')}</p>}
      {overview.isError && <p role="alert">{t('errors.generic')}</p>}
      {overview.data && (!connection || editing) && (
        <ConnectForm
          connection={connection}
          providers={overview.data.providers}
          onCancel={connection ? () => setEditing(false) : undefined}
          onSaved={() => {
            setEditing(false);
            setNote(null);
          }}
        />
      )}
      {connection && !editing && (
        <>
          <ConnectionCard
            connection={connection}
            onEdit={() => setEditing(true)}
            onDisconnected={setNote}
          />
          <EspStatusCard connection={connection} />
          <WebhookCard connection={connection} />
          <Segments segments={overview.data?.segments ?? []} />
        </>
      )}
    </>
  );
}

type ListMode = 'keep' | 'name' | 'id';

function ConnectForm({
  connection,
  providers,
  onCancel,
  onSaved,
}: {
  connection: EspConnection | null;
  providers: string[];
  onCancel?: () => void;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const failed = useFailure();
  const setOverview = useSetEspOverview();
  const ids = useId();
  const [provider, setProvider] = useState(connection?.provider ?? providers[0] ?? 'brevo');
  const [apiKey, setApiKey] = useState('');
  const [mode, setMode] = useState<ListMode>(connection ? 'keep' : 'name');
  const [listName, setListName] = useState(DEFAULT_LIST);
  const [listId, setListId] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input: EspConnectionInput = { provider };
    if (apiKey.trim()) input.api_key = apiKey.trim();
    if (mode === 'name') input.audience_list_name = listName.trim();
    if (mode === 'id') input.audience_list_id = listId.trim();
    setBusy(true);
    try {
      setOverview(await saveEspConnection(organization.slug, input));
      setApiKey('');
      toast({ message: t(connection ? 'newsletterEsp.saved' : 'newsletterEsp.connected') });
      onSaved();
    } catch (caught) {
      failed(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="settings-form esp-card"
      aria-label={connection ? t('newsletterEsp.change') : t('newsletterEsp.connect')}
      autoComplete="off"
      onSubmit={(event) => void submit(event)}
    >
      <h2>{connection ? t('newsletterEsp.change') : t('newsletterEsp.connect')}</h2>
      <fieldset className="settings-form" disabled={busy}>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-provider`}>{t('newsletterEsp.provider')}</label>
          <select
            id={`${ids}-provider`}
            value={provider}
            onChange={(event) => setProvider(event.target.value)}
          >
            {providers.map((value) => (
              <option key={value} value={value}>
                {t(`fields.esp_connection.provider.${value}`, { defaultValue: value })}
              </option>
            ))}
          </select>
        </div>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-key`}>{t('newsletterEsp.apiKey')}</label>
          <input
            id={`${ids}-key`}
            type="password"
            autoComplete="new-password"
            spellCheck={false}
            required={!connection}
            maxLength={200}
            value={apiKey}
            aria-describedby={`${ids}-key-help`}
            onChange={(event) => setApiKey(event.target.value)}
          />
          <p id={`${ids}-key-help`} className="settings-form__hint">
            {connection
              ? t('newsletterEsp.apiKeyKeep', { hint: connection.api_key_hint })
              : t('newsletterEsp.apiKeyHelp')}
          </p>
        </div>
        <fieldset className="settings-form__field">
          <legend>{t('newsletterEsp.list.title')}</legend>
          {connection && (
            <label>
              <input
                type="radio"
                name={`${ids}-mode`}
                checked={mode === 'keep'}
                onChange={() => setMode('keep')}
              />{' '}
              {t('newsletterEsp.list.keep', {
                name: connection.audience_list_name ?? connection.audience_list_id,
              })}
            </label>
          )}
          <label>
            <input
              type="radio"
              name={`${ids}-mode`}
              checked={mode === 'name'}
              onChange={() => setMode('name')}
            />{' '}
            {t('newsletterEsp.list.byName')}
          </label>
          {mode === 'name' && (
            <input
              type="text"
              aria-label={t('newsletterEsp.list.name')}
              required
              maxLength={200}
              value={listName}
              onChange={(event) => setListName(event.target.value)}
            />
          )}
          <label>
            <input
              type="radio"
              name={`${ids}-mode`}
              checked={mode === 'id'}
              onChange={() => setMode('id')}
            />{' '}
            {t('newsletterEsp.list.byId')}
          </label>
          {mode === 'id' && (
            <input
              type="text"
              inputMode="numeric"
              aria-label={t('newsletterEsp.list.id')}
              required
              maxLength={64}
              value={listId}
              onChange={(event) => setListId(event.target.value)}
            />
          )}
        </fieldset>
        <div className="settings-form__actions">
          <button type="submit" className="button button--primary">
            {connection ? t('newsletterEsp.save') : t('newsletterEsp.connectButton')}
          </button>
          {onCancel && (
            <button type="button" className="button" onClick={onCancel}>
              {t('newsletterEsp.cancel')}
            </button>
          )}
        </div>
      </fieldset>
    </form>
  );
}

function ConnectionCard({
  connection,
  onEdit,
  onDisconnected,
}: {
  connection: EspConnection;
  onEdit: () => void;
  onDisconnected: (note: string) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const failed = useFailure();
  const refresh = useRefreshEsp();
  const formatTime = useFormatTime();
  const titleId = useId();
  const [busy, setBusy] = useState(false);
  const [test, setTest] = useState<{ ok: boolean; text: string } | null>(null);
  const [confirming, setConfirming] = useState(false);
  const dashboard = DASHBOARDS[connection.provider];
  const providerName = t(`fields.esp_connection.provider.${connection.provider}`, {
    defaultValue: connection.provider,
  });

  async function runTest() {
    setBusy(true);
    setTest(null);
    try {
      const result = await testEsp(organization.slug);
      setTest(
        result.ok
          ? { ok: true, text: t('newsletterEsp.test.ok') }
          : {
              ok: false,
              text: t('newsletterEsp.test.failed', {
                reason: failureText(result.code ?? 'internal_error', t),
              }),
            },
      );
    } catch (caught) {
      setTest({
        ok: false,
        text: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'),
      });
    } finally {
      setBusy(false);
    }
  }

  async function disconnect() {
    setBusy(true);
    try {
      const { pending_erasures: pending } = await disconnectEsp(organization.slug);
      setConfirming(false);
      onDisconnected(
        [
          t('newsletterEsp.disconnect.done'),
          pending > 0 ? t('newsletterEsp.disconnect.pendingErasures', { count: pending }) : '',
        ]
          .filter(Boolean)
          .join(' '),
      );
      await refresh();
    } catch (caught) {
      failed(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="settings-form esp-card" aria-labelledby={titleId}>
      <h2 id={titleId}>{t('newsletterEsp.connection')}</h2>
      <dl className="esp-card__facts">
        <dt>{t('newsletterEsp.provider')}</dt>
        <dd>{providerName}</dd>
        <dt>{t('newsletterEsp.apiKey')}</dt>
        <dd>
          <code>{connection.api_key_hint}</code>
        </dd>
        <dt>{t('newsletterEsp.list.title')}</dt>
        <dd>
          {connection.audience_list_name ?? '–'}{' '}
          <span className="settings-form__hint">
            ({t('newsletterEsp.list.idShort', { id: connection.audience_list_id })})
          </span>
        </dd>
        {connection.connected_at && (
          <>
            <dt>{t('newsletterEsp.connectedAt')}</dt>
            <dd>{formatTime(connection.connected_at)}</dd>
          </>
        )}
      </dl>
      {dashboard && (
        <p>
          <a href={dashboard} target="_blank" rel="noopener noreferrer">
            {t('newsletterEsp.dashboard', { provider: providerName })}
          </a>
        </p>
      )}
      {test && (
        <p
          className={test.ok ? 'settings-form__hint' : 'settings-form__warning'}
          role={test.ok ? 'status' : 'alert'}
        >
          {test.text}
        </p>
      )}
      <div className="settings-form__actions">
        <button type="button" className="button" disabled={busy} onClick={() => void runTest()}>
          {t('newsletterEsp.test.button')}
        </button>
        <button type="button" className="button" onClick={onEdit}>
          {t('newsletterEsp.change')}
        </button>
        <button type="button" className="button" onClick={() => setConfirming(true)}>
          {t('newsletterEsp.disconnect.button')}
        </button>
      </div>
      {confirming && (
        <ConfirmMailDialog
          title={t('newsletterEsp.disconnect.title')}
          text={t('newsletterEsp.disconnect.text')}
          confirmLabel={t('newsletterEsp.disconnect.button')}
          busy={busy}
          onConfirm={() => void disconnect()}
          onCancel={() => setConfirming(false)}
        />
      )}
    </section>
  );
}

/** The ESP's webhook (#142): opt-outs, bounces, complaints and confirmed signups. */
function WebhookCard({ connection }: { connection: EspConnection }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const failed = useFailure();
  const setOverview = useSetEspOverview();
  const formatTime = useFormatTime();
  const titleId = useId();
  const [busy, setBusy] = useState(false);
  const applied = connection.last_reconcile_result?.applied;

  async function register(rotate: boolean) {
    setBusy(true);
    try {
      setOverview(await registerEspWebhook(organization.slug, rotate));
      toast({ message: t('newsletterEsp.webhook.registered') });
    } catch (caught) {
      failed(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="settings-form esp-card" aria-labelledby={titleId}>
      <h2 id={titleId}>{t('newsletterEsp.webhook.title')}</h2>
      <p className="settings-form__hint">{t('newsletterEsp.webhook.explain')}</p>
      {connection.webhook_warning && (
        <p className="settings-form__warning" role="alert">
          {t('newsletterEsp.webhook.warning')}
        </p>
      )}
      {connection.webhook_registered ? (
        <dl className="esp-card__facts">
          <dt>{t('newsletterEsp.webhook.registeredAt')}</dt>
          <dd>
            {connection.webhook_registered_at ? formatTime(connection.webhook_registered_at) : '–'}
          </dd>
          <dt>{t('newsletterEsp.webhook.lastWebhook')}</dt>
          <dd>
            {connection.last_webhook_at
              ? formatTime(connection.last_webhook_at)
              : t('newsletterEsp.webhook.none')}
          </dd>
          <dt>{t('newsletterEsp.webhook.lastReconcile')}</dt>
          <dd>
            {connection.last_reconciled_at
              ? t('newsletterEsp.webhook.reconciled', {
                  time: formatTime(connection.last_reconciled_at),
                  count: typeof applied === 'number' ? applied : 0,
                })
              : t('newsletterEsp.webhook.none')}
          </dd>
        </dl>
      ) : (
        <p role="status">{t('newsletterEsp.webhook.notRegistered')}</p>
      )}
      <div className="settings-form__actions">
        <button
          type="button"
          className={connection.webhook_registered ? 'button' : 'button button--primary'}
          disabled={busy}
          onClick={() => void register(connection.webhook_registered)}
        >
          {connection.webhook_registered
            ? t('newsletterEsp.webhook.rotate')
            : t('newsletterEsp.webhook.register')}
        </button>
      </div>
    </section>
  );
}

function Segments({ segments }: { segments: NewsletterSegment[] }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const failed = useFailure();
  const refresh = useRefreshEsp();
  const titleId = useId();
  const [dialog, setDialog] = useState<NewsletterSegment | 'new' | null>(null);
  const [removing, setRemoving] = useState<NewsletterSegment | null>(null);
  const [busy, setBusy] = useState(false);

  async function remove(segment: NewsletterSegment) {
    setBusy(true);
    try {
      await deleteSegment(organization.slug, segment.id);
      setRemoving(null);
      toast({ message: t('newsletterEsp.segments.deleted') });
      await refresh();
    } catch (caught) {
      failed(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="settings-form esp-card" aria-labelledby={titleId}>
      <h2 id={titleId}>{t('newsletterEsp.segments.title')}</h2>
      <p className="settings-form__hint">{t('newsletterEsp.segments.explain')}</p>
      {segments.length === 0 ? (
        <p>{t('newsletterEsp.segments.empty')}</p>
      ) : (
        <table className="esp-segments">
          <caption className="visually-hidden">{t('newsletterEsp.segments.title')}</caption>
          <thead>
            <tr>
              <th scope="col">{t('newsletterEsp.segments.name')}</th>
              <th scope="col">{t('newsletterEsp.segments.view')}</th>
              <th scope="col">{t('newsletterEsp.segments.status')}</th>
              <th scope="col">
                <span className="visually-hidden">{t('newsletterEsp.segments.actions')}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {segments.map((segment) => (
              <tr key={segment.id}>
                <td>{segment.name}</td>
                <td>{segment.saved_view_name ?? t('newsletterEsp.segments.viewGone')}</td>
                <td>
                  {segment.is_active
                    ? t('newsletterEsp.segments.activeState')
                    : t('newsletterEsp.segments.inactiveState')}
                </td>
                <td className="esp-segments__actions">
                  <button
                    type="button"
                    className="button button--small"
                    aria-label={t('newsletterEsp.segments.editNamed', { name: segment.name })}
                    onClick={() => setDialog(segment)}
                  >
                    {t('newsletterEsp.segments.editShort')}
                  </button>
                  <button
                    type="button"
                    className="button button--small"
                    aria-label={t('newsletterEsp.segments.deleteNamed', { name: segment.name })}
                    onClick={() => setRemoving(segment)}
                  >
                    {t('newsletterEsp.segments.delete')}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="settings-form__actions">
        <button type="button" className="button" onClick={() => setDialog('new')}>
          {t('newsletterEsp.segments.new')}
        </button>
      </div>
      {dialog && (
        <SegmentDialog
          segment={dialog === 'new' ? undefined : dialog}
          onClose={() => setDialog(null)}
        />
      )}
      {removing && (
        <ConfirmMailDialog
          title={t('newsletterEsp.segments.deleteTitle', { name: removing.name })}
          text={t('newsletterEsp.segments.deleteText')}
          confirmLabel={t('newsletterEsp.segments.delete')}
          busy={busy}
          onConfirm={() => void remove(removing)}
          onCancel={() => setRemoving(null)}
        />
      )}
    </section>
  );
}
