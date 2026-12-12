import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import {
  type CreatedOrganization,
  fetchAdminOrganizations,
  type OrganizationKind,
} from '@/api/adminOrganizations';
import { NotFoundPage } from '@/components/states/NotFoundPage';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useSession } from '@/lib/session';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { orgPath } from '@/org/useOrg';
import { AdminInviteDialog } from '@/pages/admin/AdminInviteDialog';
import { AdminNav } from '@/pages/admin/AdminNav';
import { CreateOrganizationForm } from '@/pages/admin/CreateOrganizationForm';
import { InvitationLinkView } from '@/pages/settings/members/InvitationLink';
import { intlLocale } from '@/i18n/locale';

import '@/pages/settings/settings.css';
import '@/pages/settings/members/members.css';
import './admin.css';

const KIND_KEYS = {
  company: 'settings.kinds.company',
  association: 'settings.kinds.association',
  other: 'settings.kinds.other',
} as const satisfies Record<OrganizationKind, string>;

/** The platform admin's organizations: list and "Skapa organisation" (#28). Everyone
 * else sees the 404 page (the API answers 404 too). */
export function AdminOrganizationsPage() {
  const { t } = useTranslation();
  const session = useSession();
  const queryClient = useQueryClient();
  const isAdmin = session.data?.is_platform_admin === true;
  const [created, setCreated] = useState<CreatedOrganization | null>(null);
  const [inviteTo, setInviteTo] = useState<string | null>(null);
  useDocumentTitle(t('admin.title'));

  const list = useQuery({
    queryKey: ['admin', 'organizations'],
    queryFn: fetchAdminOrganizations,
    enabled: isAdmin,
  });
  const formatter = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), { dateStyle: 'short', timeZone: 'Europe/Stockholm' }),
    [],
  );

  if (!isAdmin) {
    return (
      <main className="placeholder">
        <NotFoundPage />
      </main>
    );
  }

  return (
    <main className="admin">
      <AdminNav />
      <header className="admin__header">
        <h1>{t('admin.title')}</h1>
        <p className="admin__hint">{t('admin.noDataAccess')}</p>
      </header>

      {created ? (
        <section className="admin__created" aria-live="polite">
          <h2>{t('admin.created.title', { name: created.organization.name })}</h2>
          {created.invitation ? (
            <>
              <p>{t('admin.created.invited', { email: created.invitation.email })}</p>
              <InvitationLinkView
                created={{
                  url: created.invitation.url,
                  invitation: {
                    id: created.invitation.id,
                    email: created.invitation.email,
                    role: 'owner',
                    message: null,
                    require_email_match: true,
                    expires_at: created.invitation.expires_at,
                    created_at: created.invitation.expires_at,
                    created_by: null,
                    state: 'pending',
                  },
                }}
                organizationName={created.organization.name}
                timeZone="Europe/Stockholm"
              />
            </>
          ) : (
            <p>
              <Link to={orgPath(created.organization.slug)}>
                {t('admin.created.open', { name: created.organization.name })}
              </Link>
            </p>
          )}
          <button type="button" className="button" onClick={() => setCreated(null)}>
            {t('admin.created.another')}
          </button>
        </section>
      ) : (
        <CreateOrganizationForm
          onCreated={(result) => {
            setCreated(result);
            void queryClient.invalidateQueries({ queryKey: ['admin', 'organizations'] });
            void queryClient.invalidateQueries({ queryKey: ['me', 'organizations'] });
          }}
        />
      )}

      <section className="admin__list">
        <h2>{t('admin.list.title')}</h2>
        {list.isPending ? (
          <RouteSkeleton />
        ) : list.isError ? (
          <p role="alert">
            {list.error instanceof ApiError ? errorMessage(list.error) : t('errors.generic')}
          </p>
        ) : list.data.organizations.length === 0 ? (
          <p className="admin__hint">{t('admin.list.empty')}</p>
        ) : (
          <table className="admin__table">
            <thead>
              <tr>
                <th scope="col">{t('admin.fields.name')}</th>
                <th scope="col">{t('admin.fields.slug')}</th>
                <th scope="col">{t('admin.fields.kind')}</th>
                <th scope="col">{t('admin.list.activeMembers')}</th>
                <th scope="col">{t('admin.list.created')}</th>
                <th scope="col">
                  <span className="visually-hidden">{t('adminUsers.columns.actions')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.data.organizations.map((org) => (
                <tr key={org.id}>
                  <td>
                    {org.name}
                    {org.archived && (
                      <span className="admin__archived"> {t('admin.list.archived')}</span>
                    )}
                  </td>
                  <td>
                    <code>{org.slug}</code>
                  </td>
                  <td>{t(KIND_KEYS[org.kind])}</td>
                  <td>{org.active_members}</td>
                  <td>
                    <time dateTime={org.created_at}>
                      {formatter.format(new Date(org.created_at))}
                    </time>
                  </td>
                  <td>
                    {!org.archived && (
                      <button
                        type="button"
                        className="button"
                        aria-label={t('admin.list.inviteTo', { name: org.name })}
                        onClick={() => setInviteTo(org.id)}
                      >
                        {t('admin.list.invite')}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {inviteTo && (
        <AdminInviteDialog
          organizationId={inviteTo}
          onClose={() => setInviteTo(null)}
          onCreated={() => void queryClient.invalidateQueries({ queryKey: ['admin'] })}
        />
      )}
    </main>
  );
}
