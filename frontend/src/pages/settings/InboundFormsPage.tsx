import { useQuery } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { usePipelines } from '@/api/deals';
import {
  createInboundEndpoint,
  type EndpointWithSecret,
  type InboundEndpoint,
  type InboundEndpointInput,
  type InboundSubmission,
  retryInboundSubmission,
  rotateInboundSecret,
  type SubmissionStatus,
  updateInboundEndpoint,
  useInboundEndpoints,
  useInboundSubmissions,
  useRefreshInboundEndpoints,
} from '@/api/inboundForms';
import { fetchAssignable } from '@/api/members';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { orgPath, useOrg } from '@/org/useOrg';

import './settings.css';
import './inbound-forms.css';

const STATUS_LABELS = {
  received: 'inbound.status.received',
  created: 'inbound.status.created',
  updated: 'inbound.status.updated',
  duplicate: 'inbound.status.duplicate',
  rejected: 'inbound.status.rejected',
  failed: 'inbound.status.failed',
} as const satisfies Record<SubmissionStatus, string>;

/** Reasons the job records, in Swedish; any other is shown as recorded. */
const REASON_LABELS = {
  email_suppressed: 'inbound.reasons.email_suppressed',
  no_lead_owner: 'inbound.reasons.no_lead_owner',
  internal_error: 'inbound.reasons.internal_error',
} as const;

function reasonText(
  reason: string,
  t: (key: (typeof REASON_LABELS)[keyof typeof REASON_LABELS]) => string,
) {
  return reason in REASON_LABELS ? t(REASON_LABELS[reason as keyof typeof REASON_LABELS]) : reason;
}

function useFailure() {
  const toast = useToast();
  const { t } = useTranslation();
  return (caught: unknown) =>
    toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
}

/**
 * Inställningar → Inkommande formulär (#123), admins only: the endpoints a website's
 * backend posts its form submissions to ("Boka demo"), their secrets (shown once) and
 * "Senaste inskick". docs/integrations/inbound-forms.md describes the website's side.
 */
export function InboundFormsPage() {
  const { t } = useTranslation();
  const endpoints = useInboundEndpoints();
  const [creating, setCreating] = useState(false);
  const [revealed, setRevealed] = useState<EndpointWithSecret | null>(null);
  return (
    <>
      <PageHeader title={t('inbound.title')} />
      <p className="settings-form__hint">{t('inbound.intro')}</p>
      {revealed && <SecretReveal value={revealed} onDone={() => setRevealed(null)} />}
      {endpoints.isPending && <p>{t('common.loading')}</p>}
      {endpoints.isError && <p role="alert">{t('errors.generic')}</p>}
      {endpoints.data?.length === 0 && !creating && <p>{t('inbound.empty')}</p>}
      {endpoints.data?.map((endpoint) => (
        <EndpointCard key={endpoint.id} endpoint={endpoint} onSecret={setRevealed} />
      ))}
      {creating ? (
        <EndpointForm
          onCancel={() => setCreating(false)}
          onSaved={(result) => {
            setCreating(false);
            if ('secret' in result) setRevealed(result);
          }}
        />
      ) : (
        <p>
          <button
            type="button"
            className="button button--primary"
            onClick={() => setCreating(true)}
          >
            {t('inbound.new')}
          </button>
        </p>
      )}
    </>
  );
}

function SecretReveal({ value, onDone }: { value: EndpointWithSecret; onDone: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const id = useId();
  async function copy() {
    await navigator.clipboard.writeText(value.secret);
    toast({ message: t('inbound.copied') });
  }
  return (
    <section className="settings-form inbound-secret" aria-labelledby={id}>
      <h2 id={id}>{t('inbound.secret.title', { name: value.endpoint.name })}</h2>
      <p className="settings-form__warning">{t('inbound.secret.once')}</p>
      <code className="inbound-secret__value" aria-label={t('inbound.secret.label')}>
        {value.secret}
      </code>
      <div className="settings-form__actions">
        <button type="button" className="button" onClick={() => void copy()}>
          {t('inbound.secret.copy')}
        </button>
        <button type="button" className="button button--primary" onClick={onDone}>
          {t('inbound.secret.done')}
        </button>
      </div>
    </section>
  );
}

function EndpointCard({
  endpoint,
  onSecret,
}: {
  endpoint: InboundEndpoint;
  onSecret: (value: EndpointWithSecret) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const failed = useFailure();
  const refresh = useRefreshInboundEndpoints();
  const pipelines = usePipelines();
  const [editing, setEditing] = useState(false);
  const [showLog, setShowLog] = useState(false);
  const [busy, setBusy] = useState(false);
  const titleId = useId();
  const pipeline = pipelines.data?.find((p) => p.id === endpoint.target_pipeline_id);
  const stage = pipeline?.stages.find((s) => s.id === endpoint.target_stage_id);

  async function copyUrl() {
    await navigator.clipboard.writeText(endpoint.url);
    toast({ message: t('inbound.copied') });
  }

  async function rotate() {
    setBusy(true);
    try {
      onSecret(await rotateInboundSecret(organization.slug, endpoint.id));
      await refresh();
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
        onCancel={() => setEditing(false)}
        onSaved={() => setEditing(false)}
      />
    );
  }

  const until = endpoint.previous_secret_valid_until
    ? new Intl.DateTimeFormat('sv-SE', {
        dateStyle: 'short',
        timeStyle: 'short',
        timeZone: organization.time_zone,
      }).format(new Date(endpoint.previous_secret_valid_until))
    : null;

  return (
    <section className="settings-form inbound-endpoint" aria-labelledby={titleId}>
      <h2 id={titleId}>
        {endpoint.name}
        {!endpoint.is_active && (
          <span className="inbound-endpoint__badge">{t('inbound.inactive')}</span>
        )}
      </h2>
      {endpoint.owner_left && (
        <p className="settings-form__warning" role="status">
          {t('inbound.ownerLeft')}
        </p>
      )}
      <dl className="inbound-endpoint__facts">
        <dt>{t('inbound.url')}</dt>
        <dd>
          <code>{endpoint.url}</code>{' '}
          <button type="button" className="button button--small" onClick={() => void copyUrl()}>
            {t('inbound.copyUrl')}
          </button>
        </dd>
        <dt>{t('inbound.form.pipeline')}</dt>
        <dd>
          {pipeline?.name ?? '–'}
          {stage ? ` · ${stage.name}` : ''}
        </dd>
      </dl>
      {until && (
        <p className="settings-form__hint">{t('inbound.secret.previousValid', { time: until })}</p>
      )}
      <div className="settings-form__actions">
        <button type="button" className="button" onClick={() => setEditing(true)}>
          {t('inbound.edit')}
        </button>
        <button type="button" className="button" disabled={busy} onClick={() => void rotate()}>
          {t('inbound.secret.rotate')}
        </button>
        <button
          type="button"
          className="button"
          aria-expanded={showLog}
          onClick={() => setShowLog((open) => !open)}
        >
          {t('inbound.submissions.title')}
        </button>
      </div>
      {showLog && <SubmissionLog endpointId={endpoint.id} />}
    </section>
  );
}

function EndpointForm({
  endpoint,
  onCancel,
  onSaved,
}: {
  endpoint?: InboundEndpoint;
  onCancel: () => void;
  onSaved: (result: EndpointWithSecret | { endpoint: InboundEndpoint }) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const failed = useFailure();
  const refresh = useRefreshInboundEndpoints();
  const pipelines = usePipelines();
  const members = useQuery({
    queryKey: ['org', organization.slug, 'members', 'assignable'],
    queryFn: () => fetchAssignable(organization.slug),
  });
  const ids = useId();
  const [name, setName] = useState(endpoint?.name ?? '');
  const [pipelineId, setPipelineId] = useState(endpoint?.target_pipeline_id ?? '');
  const [stageId, setStageId] = useState(endpoint?.target_stage_id ?? '');
  const [ownerId, setOwnerId] = useState(endpoint?.default_owner_user_id ?? '');
  const [active, setActive] = useState(endpoint?.is_active ?? true);
  const [busy, setBusy] = useState(false);
  // Until a pipeline is picked, the default one (or the first).
  const chosenPipeline =
    pipelines.data?.find((p) => p.id === pipelineId) ??
    pipelines.data?.find((p) => p.is_default) ??
    pipelines.data?.[0];
  const openStages = chosenPipeline?.stages.filter((s) => s.category === 'open') ?? [];
  const chosenStage = openStages.some((s) => s.id === stageId) ? stageId : '';

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!chosenPipeline) return;
    const input: InboundEndpointInput = {
      name: name.trim(),
      target_pipeline_id: chosenPipeline.id,
      target_stage_id: chosenStage || null,
      default_owner_user_id: ownerId || null,
      is_active: active,
    };
    setBusy(true);
    try {
      const result = endpoint
        ? await updateInboundEndpoint(organization.slug, endpoint.id, input)
        : await createInboundEndpoint(organization.slug, input);
      await refresh();
      toast({ message: t(endpoint ? 'inbound.saved' : 'inbound.created') });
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
      aria-label={endpoint ? t('inbound.edit') : t('inbound.new')}
      onSubmit={(event) => void submit(event)}
    >
      <fieldset className="settings-form" disabled={busy}>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-name`}>{t('inbound.form.name')}</label>
          <input
            id={`${ids}-name`}
            type="text"
            required
            maxLength={100}
            placeholder={t('inbound.form.namePlaceholder')}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </div>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-pipeline`}>{t('inbound.form.pipeline')}</label>
          <select
            id={`${ids}-pipeline`}
            value={chosenPipeline?.id ?? ''}
            onChange={(event) => {
              setPipelineId(event.target.value);
              setStageId('');
            }}
          >
            {pipelines.data?.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-stage`}>{t('inbound.form.stage')}</label>
          <select
            id={`${ids}-stage`}
            value={chosenStage}
            onChange={(event) => setStageId(event.target.value)}
          >
            <option value="">{t('inbound.form.stageDefault')}</option>
            {openStages.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </div>
        <div className="settings-form__field">
          <label htmlFor={`${ids}-owner`}>{t('inbound.form.owner')}</label>
          <select
            id={`${ids}-owner`}
            value={ownerId}
            onChange={(event) => setOwnerId(event.target.value)}
          >
            <option value="">{t('inbound.form.ownerNone')}</option>
            {members.data?.members.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </select>
        </div>
        <label className="inbound-endpoint__check">
          <input
            type="checkbox"
            checked={active}
            onChange={(event) => setActive(event.target.checked)}
          />{' '}
          {t('inbound.form.active')}
        </label>
        <div className="settings-form__actions">
          <button type="submit" className="button button--primary" disabled={!chosenPipeline}>
            {endpoint ? t('inbound.form.save') : t('inbound.form.create')}
          </button>
          <button type="button" className="button" onClick={onCancel}>
            {t('inbound.form.cancel')}
          </button>
        </div>
      </fieldset>
    </form>
  );
}

function SubmissionLog({ endpointId }: { endpointId: string }) {
  const { t } = useTranslation();
  const submissions = useInboundSubmissions(endpointId);
  if (submissions.isPending) return <p>{t('common.loading')}</p>;
  if (submissions.isError) return <p role="alert">{t('errors.generic')}</p>;
  if (submissions.data.length === 0) return <p>{t('inbound.submissions.empty')}</p>;
  return (
    <table className="inbound-log">
      <caption className="visually-hidden">{t('inbound.submissions.title')}</caption>
      <thead>
        <tr>
          <th scope="col">{t('inbound.submissions.time')}</th>
          <th scope="col">{t('inbound.submissions.status')}</th>
          <th scope="col">{t('inbound.submissions.records')}</th>
          <th scope="col">
            <span className="visually-hidden">{t('inbound.submissions.actions')}</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {submissions.data.map((row) => (
          <SubmissionRow
            key={row.id}
            endpointId={endpointId}
            row={row}
            onRetried={() => void submissions.refetch()}
          />
        ))}
      </tbody>
    </table>
  );
}

function SubmissionRow({
  endpointId,
  row,
  onRetried,
}: {
  endpointId: string;
  row: InboundSubmission;
  onRetried: () => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const failed = useFailure();
  const [busy, setBusy] = useState(false);
  const time = new Intl.DateTimeFormat('sv-SE', {
    dateStyle: 'short',
    timeStyle: 'short',
    timeZone: organization.time_zone,
  }).format(new Date(row.received_at));

  async function retry() {
    setBusy(true);
    try {
      await retryInboundSubmission(organization.slug, endpointId, row.id);
      toast({ message: t('inbound.submissions.retried') });
      onRetried();
    } catch (caught) {
      failed(caught);
    } finally {
      setBusy(false);
    }
  }

  const links = [
    row.deal && { href: `/deals/${row.deal.id}`, name: row.deal.name },
    row.person && { href: `/people/${row.person.id}`, name: row.person.name },
    row.company && { href: `/companies/${row.company.id}`, name: row.company.name },
  ].filter((link): link is { href: string; name: string } => Boolean(link));

  return (
    <tr>
      <td>{time}</td>
      <td>
        {t(STATUS_LABELS[row.status])}
        {row.error && <span className="inbound-log__error"> – {reasonText(row.error, t)}</span>}
      </td>
      <td>
        {links.map((link, index) => (
          <span key={link.href}>
            {index > 0 && ', '}
            <Link to={orgPath(organization.slug, link.href)}>{link.name}</Link>
          </span>
        ))}
      </td>
      <td>
        {row.can_retry && (
          <button
            type="button"
            className="button button--small"
            disabled={busy}
            onClick={() => void retry()}
          >
            {t('inbound.submissions.retry')}
          </button>
        )}
      </td>
    </tr>
  );
}
