import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router';

import { fetchHandoverPreview, handOver, type HandoverResult } from '@/api/handover';
import { fetchMembers } from '@/api/members';
import { MemberPicker } from '@/components/members/MemberPicker';
import { capitalize, entityLabel } from '@/components/records/entityLabels';
import { PageHeader } from '@/components/shell/PageHeader';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useSession } from '@/lib/session';
import { usePermission } from '@/org/usePermission';
import { orgPath, useOrg } from '@/org/useOrg';

import './handover.css';

const NOTE_MAX = 2000;

/**
 * Överlämning (#31): hand everything a member is responsible for over to a colleague,
 * with an optional note. Owners and admins for anyone, members for themselves.
 */
export function HandoverWizard() {
  const { t } = useTranslation();
  const { userId = '' } = useParams();
  const { organization } = useOrg();
  const session = useSession();
  const queryClient = useQueryClient();
  const canAny = usePermission('handover.any');
  const canOwn = usePermission('handover.own');
  const isSelf = session.data?.user.id === userId;
  const allowed = canAny || (canOwn && isSelf);
  const noteId = useId();

  const [toUserId, setToUserId] = useState<string | null>(null);
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [unchecked, setUnchecked] = useState<Set<string>>(new Set());
  const [note, setNote] = useState('');
  const [result, setResult] = useState<HandoverResult | null>(null);

  const preview = useQuery({
    queryKey: ['org', organization.slug, 'handover', userId, includeDeleted],
    queryFn: () => fetchHandoverPreview(organization.slug, userId, includeDeleted),
    enabled: allowed && userId !== '',
  });
  const members = useQuery({
    queryKey: ['org', organization.slug, 'members', 'all'],
    queryFn: () => fetchMembers(organization.slug, 'all'),
    enabled: allowed,
  });
  const names = useMemo(
    () => new Map((members.data?.members ?? []).map((m) => [m.user_id, m.name])),
    [members.data],
  );
  const fromName = names.get(userId) ?? (isSelf ? session.data?.user.display_name : '') ?? '';

  const types = preview.data?.types ?? [];
  const selected = types.filter((type) => type.count > 0 && !unchecked.has(type.entity_type));
  const total = selected.reduce((sum, type) => sum + type.count, 0);
  const sameUser = toUserId === userId;

  const submit = useMutation({
    mutationFn: () =>
      handOver(organization.slug, {
        from_user_id: userId,
        to_user_id: toUserId ?? '',
        records: Object.fromEntries(selected.map((type) => [type.entity_type, type.ids])),
        include_deleted: includeDeleted,
        note: note.trim() || null,
      }),
    onSuccess: async (data) => {
      setResult(data);
      await queryClient.invalidateQueries({ queryKey: ['org', organization.slug] });
    },
  });

  if (!allowed) return <NotFoundPage />;

  function typeLabel(labelKey: string, entityType: string): string {
    return capitalize(entityLabel(labelKey, 'singular', entityType));
  }

  if (result) {
    const toName = names.get(result.to_user_id) ?? '';
    return (
      <>
        <PageHeader title={t('handover.title')} />
        <section className="handover">
          <p role="status">{t('handover.done', { count: result.moved, name: toName })}</p>
          {result.skipped > 0 && (
            <p className="handover__warning">{t('handover.skipped', { count: result.skipped })}</p>
          )}
          <p>
            <Link to={orgPath(organization.slug, '/settings/members')}>
              {t('handover.backToMembers')}
            </Link>
          </p>
        </section>
      </>
    );
  }

  return (
    <>
      <PageHeader title={t('handover.title')} />
      <section className="handover">
        {preview.isPending ? (
          <RouteSkeleton />
        ) : preview.isError ? (
          <p role="alert">
            {preview.error instanceof ApiError ? errorMessage(preview.error) : t('errors.generic')}
          </p>
        ) : (
          <form
            className="handover__form"
            onSubmit={(event) => {
              event.preventDefault();
              submit.mutate();
            }}
          >
            <div className="handover__step">
              <h2>{t('handover.steps.who')}</h2>
              <p>
                <span className="handover__label">{t('handover.from')}</span> {fromName}
              </p>
              <div className="handover__to">
                <span className="handover__label">{t('handover.to')}</span>
                <MemberPicker
                  label={t('handover.to')}
                  value={
                    toUserId
                      ? {
                          id: toUserId,
                          name: names.get(toUserId) ?? '',
                          active: true,
                          readOnly: false,
                        }
                      : null
                  }
                  onChange={setToUserId}
                />
              </div>
              {sameUser && (
                <p className="handover__warning" role="alert">
                  {t('handover.sameUser')}
                </p>
              )}
            </div>

            <fieldset className="handover__step">
              <legend>{t('handover.steps.what')}</legend>
              {types.every((type) => type.count === 0) ? (
                <p className="handover__empty">{t('handover.empty', { name: fromName })}</p>
              ) : (
                types.map((type) => (
                  <label key={type.entity_type} className="handover__type">
                    <input
                      type="checkbox"
                      disabled={type.count === 0}
                      checked={type.count > 0 && !unchecked.has(type.entity_type)}
                      onChange={(event) =>
                        setUnchecked((current) => {
                          const next = new Set(current);
                          if (event.target.checked) next.delete(type.entity_type);
                          else next.add(type.entity_type);
                          return next;
                        })
                      }
                    />
                    {t('handover.typeCount', {
                      label: typeLabel(type.label_key, type.entity_type),
                      count: type.count,
                    })}
                  </label>
                ))
              )}
              <label className="handover__type handover__trash">
                <input
                  type="checkbox"
                  checked={includeDeleted}
                  onChange={(event) => {
                    // A new preview starts with every type checked again.
                    setUnchecked(new Set());
                    setIncludeDeleted(event.target.checked);
                  }}
                />
                {t('handover.includeDeleted')}
              </label>
            </fieldset>

            <div className="handover__step">
              <label htmlFor={noteId}>
                <h2>{t('handover.note')}</h2>
              </label>
              <textarea
                id={noteId}
                maxLength={NOTE_MAX}
                rows={4}
                placeholder={t('handover.notePlaceholder')}
                value={note}
                onChange={(event) => setNote(event.target.value)}
              />
            </div>

            <div className="handover__step">
              <h2>{t('handover.steps.summary')}</h2>
              <p>
                {toUserId && !sameUser
                  ? t('handover.summary', {
                      count: total,
                      from: fromName,
                      to: names.get(toUserId) ?? '',
                    })
                  : t('handover.pickReceiver')}
              </p>
              {submit.isError && (
                <p className="handover__warning" role="alert">
                  {submit.error instanceof ApiError && submit.error.code === 'owner_not_assignable'
                    ? t('handover.notAssignable')
                    : submit.error instanceof ApiError
                      ? errorMessage(submit.error)
                      : t('errors.generic')}
                </p>
              )}
              <button
                type="submit"
                className="button button--primary"
                disabled={!toUserId || sameUser || total === 0 || submit.isPending}
              >
                {t('handover.submit', { count: total })}
              </button>
            </div>
          </form>
        )}
      </section>
    </>
  );
}
