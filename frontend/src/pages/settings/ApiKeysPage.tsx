import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type ApiKey,
  createApiKey,
  type CreatedApiKey,
  fetchApiKeys,
  type NewApiKey,
  revokeApiKey,
} from '@/api/apiKeys';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { TableScroll } from '@/components/table/TableScroll';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

import './api-keys.css';
import './security.css';

const STATE_KEYS = {
  active: 'apiKeys.state.active',
  expired: 'apiKeys.state.expired',
  revoked: 'apiKeys.state.revoked',
} as const;

/** The OpenAPI document of the public API (#135), served without a key. */
const OPENAPI_URL = '/api/v1/openapi.json';

function messageOf(error: unknown, fallback: string): string {
  return error instanceof ApiError ? errorMessage(error) : fallback;
}

/** Inställningar → API (#135): the organization's API keys, for owners and admins. */
export function ApiKeysPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const queryKey = ['org', organization.slug, 'api-keys'];
  const [created, setCreated] = useState<CreatedApiKey | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const keys = useQuery({ queryKey, queryFn: () => fetchApiKeys(organization.slug) });
  const dateTime = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), {
        dateStyle: 'short',
        timeStyle: 'short',
        timeZone: organization.time_zone,
      }),
    [organization.time_zone],
  );

  const refresh = () => queryClient.invalidateQueries({ queryKey });
  const create = useMutation({
    mutationFn: (body: NewApiKey) => createApiKey(organization.slug, body),
    onSuccess: async (result) => {
      setCreated(result);
      setNotice(null);
      await refresh();
    },
  });
  const revoke = useMutation({
    mutationFn: (key: ApiKey) => revokeApiKey(organization.slug, key.id),
    onSuccess: async () => {
      setConfirming(null);
      setNotice(t('apiKeys.revoked'));
      await refresh();
    },
    onError: (error) => setNotice(messageOf(error, t('errors.generic'))),
  });

  const list = keys.data?.api_keys ?? [];

  return (
    <>
      <PageHeader title={t('apiKeys.title')} />
      <section className="api-keys">
        <p className="security__hint">{t('apiKeys.intro')}</p>
        <p className="security__hint">
          {t('apiKeys.docs')} <a href={OPENAPI_URL}>{OPENAPI_URL}</a>
        </p>
        {keys.data?.review_departed && (
          <p className="api-keys__banner" role="status">
            {t('apiKeys.reviewDeparted')}
          </p>
        )}

        {created ? (
          <CreatedKey created={created} onDone={() => setCreated(null)} />
        ) : (
          <CreateForm
            pending={create.isPending}
            error={create.isError ? messageOf(create.error, t('errors.generic')) : null}
            onSubmit={(body) => create.mutate(body)}
          />
        )}

        {notice && (
          <p className="security__notice" role="status">
            {notice}
          </p>
        )}
        {keys.isPending ? (
          <RouteSkeleton />
        ) : keys.isError ? (
          <p role="alert">{messageOf(keys.error, t('errors.generic'))}</p>
        ) : list.length === 0 ? (
          <p className="api-keys__empty">{t('apiKeys.empty')}</p>
        ) : (
          <TableScroll label={t('apiKeys.title')}>
            <table className="security__table">
              <thead>
                <tr>
                  <th scope="col">{t('apiKeys.columns.prefix')}</th>
                  <th scope="col">{t('apiKeys.columns.name')}</th>
                  <th scope="col">{t('apiKeys.columns.scopes')}</th>
                  <th scope="col">{t('apiKeys.columns.lastUsed')}</th>
                  <th scope="col">{t('apiKeys.columns.createdBy')}</th>
                  <th scope="col">{t('apiKeys.columns.state')}</th>
                  <th scope="col">
                    <span className="visually-hidden">{t('apiKeys.revoke')}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {list.map((key) => (
                  <tr key={key.id}>
                    <td>
                      <code className="api-keys__prefix">{key.prefix}</code>
                    </td>
                    <td>{key.name}</td>
                    <td>
                      {key.scopes.includes('write')
                        ? t('apiKeys.access.readWrite')
                        : t('apiKeys.access.read')}
                    </td>
                    <td>
                      {key.last_used_at ? (
                        <time dateTime={key.last_used_at}>
                          {dateTime.format(new Date(key.last_used_at))}
                        </time>
                      ) : (
                        t('apiKeys.neverUsed')
                      )}
                    </td>
                    <td>
                      {!key.created_by
                        ? t('apiKeys.unknownCreator')
                        : key.created_by.active
                          ? key.created_by.name
                          : t('apiKeys.createdByLeft', { name: key.created_by.name ?? '' })}
                    </td>
                    <td>
                      {t(STATE_KEYS[key.state])}
                      {key.state === 'active' && key.expires_at && (
                        <span className="security__method">
                          {t('apiKeys.validUntil', {
                            date: dateTime.format(new Date(key.expires_at)),
                          })}
                        </span>
                      )}
                    </td>
                    <td>
                      {key.state !== 'revoked' &&
                        (confirming === key.id ? (
                          <span className="api-keys__confirm">
                            <span>{t('apiKeys.revokeConfirm', { name: key.name })}</span>
                            <button
                              type="button"
                              className="button button--danger"
                              disabled={revoke.isPending}
                              onClick={() => revoke.mutate(key)}
                            >
                              {t('apiKeys.revoke')}
                            </button>
                            <button
                              type="button"
                              className="button"
                              onClick={() => setConfirming(null)}
                            >
                              {t('apiKeys.cancel')}
                            </button>
                          </span>
                        ) : (
                          <button
                            type="button"
                            className="button"
                            aria-label={t('apiKeys.revokeRow', { name: key.name })}
                            onClick={() => setConfirming(key.id)}
                          >
                            {t('apiKeys.revoke')}
                          </button>
                        ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        )}
      </section>
    </>
  );
}

function CreateForm({
  pending,
  error,
  onSubmit,
}: {
  pending: boolean;
  error: string | null;
  onSubmit: (body: NewApiKey) => void;
}) {
  const { t } = useTranslation();
  const ids = { name: useId(), access: useId(), validUntil: useId() };
  const [name, setName] = useState('');
  const [access, setAccess] = useState<NewApiKey['access']>('read');
  const [validUntil, setValidUntil] = useState('');

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    onSubmit({ name: name.trim(), access, ...(validUntil ? { valid_until: validUntil } : {}) });
  }

  return (
    <form className="settings-form api-keys__form" onSubmit={submit}>
      <h2 className="security__title">{t('apiKeys.create.title')}</h2>
      <div className="settings-form__field">
        <label htmlFor={ids.name}>{t('apiKeys.create.name')}</label>
        <input
          id={ids.name}
          type="text"
          required
          maxLength={100}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <span className="settings-form__hint">{t('apiKeys.create.nameHint')}</span>
      </div>
      <div className="settings-form__field">
        <label htmlFor={ids.access}>{t('apiKeys.create.access')}</label>
        <select
          id={ids.access}
          value={access}
          onChange={(event) => setAccess(event.target.value as NewApiKey['access'])}
        >
          <option value="read">{t('apiKeys.access.read')}</option>
          <option value="read_write">{t('apiKeys.access.readWrite')}</option>
        </select>
        {access === 'read_write' && (
          <span className="settings-form__hint">{t('apiKeys.create.writeHint')}</span>
        )}
      </div>
      <div className="settings-form__field">
        <label htmlFor={ids.validUntil}>{t('apiKeys.create.validUntil')}</label>
        <input
          id={ids.validUntil}
          type="date"
          value={validUntil}
          onChange={(event) => setValidUntil(event.target.value)}
        />
        <span className="settings-form__hint">{t('apiKeys.create.validUntilHint')}</span>
      </div>
      {error && (
        <p className="settings-form__error" role="alert">
          {error}
        </p>
      )}
      <div className="settings-form__actions">
        <button type="submit" className="button button--primary" disabled={pending}>
          {t('apiKeys.create.submit')}
        </button>
      </div>
    </form>
  );
}

/** The new key, shown this once. */
function CreatedKey({ created, onDone }: { created: CreatedApiKey; onDone: () => void }) {
  const { t } = useTranslation();
  const keyId = useId();
  const [copied, setCopied] = useState(false);

  async function copy() {
    await navigator.clipboard.writeText(created.key);
    setCopied(true);
  }

  return (
    <div className="api-keys__created">
      <h2 className="security__title">
        {t('apiKeys.created.title', { name: created.api_key.name })}
      </h2>
      <p className="api-keys__once">{t('apiKeys.created.once')}</p>
      <label htmlFor={keyId}>{t('apiKeys.created.label')}</label>
      <input
        id={keyId}
        type="text"
        readOnly
        value={created.key}
        className="api-keys__key"
        onFocus={(event) => event.currentTarget.select()}
      />
      <div className="settings-form__actions">
        <button type="button" className="button" onClick={() => void copy()}>
          {t('apiKeys.created.copy')}
        </button>
        <button type="button" className="button button--primary" onClick={onDone}>
          {t('apiKeys.created.done')}
        </button>
        {copied && (
          <span className="settings-form__status" role="status">
            {t('apiKeys.created.copied')}
          </span>
        )}
      </div>
    </div>
  );
}
