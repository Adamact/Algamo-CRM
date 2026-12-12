import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  fetchInvitations,
  type Invitation,
  type InvitationWithLink,
  revokeInvitation,
  rotateInvitation,
} from '@/api/invitations';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { roleLabel } from '@/org/roles';
import { useOrg } from '@/org/useOrg';
import { InvitationLink } from '@/pages/settings/members/InvitationLink';
import { InviteDialog } from '@/pages/settings/members/InviteDialog';
import { TableScroll } from '@/components/table/TableScroll';
import { intlLocale } from '@/i18n/locale';

import '@/components/records/records.css';

const STATE_KEYS = {
  pending: 'invitations.states.pending',
  expired: 'invitations.states.expired',
  revoked: 'invitations.states.revoked',
  accepted: 'invitations.states.accepted',
} as const;

/** "Bjud in medlem" and "Väntande inbjudningar" on the Medlemmar page (members.invite). */
export function InvitationsArea() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const titleId = useId();
  const [inviting, setInviting] = useState(false);
  const [rotated, setRotated] = useState<InvitationWithLink | null>(null);
  const rotatedPanel = useRef<HTMLDivElement>(null);
  // The new link's dialog: focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(rotatedPanel, rotated !== null, () => setRotated(null));
  const [error, setError] = useState<string | null>(null);

  const queryKey = ['org', organization.slug, 'invitations'];
  const invitations = useQuery({
    queryKey,
    queryFn: () => fetchInvitations(organization.slug),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey });
  const date = useMemo(
    () =>
      new Intl.DateTimeFormat(intlLocale(), {
        dateStyle: 'medium',
        timeZone: organization.time_zone,
      }),
    [organization.time_zone],
  );

  async function act(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      await refresh();
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    }
  }

  const rows = invitations.data?.invitations ?? [];
  const open = (invitation: Invitation) =>
    invitation.state === 'pending' || invitation.state === 'expired';

  return (
    <section className="invitations" aria-labelledby={titleId}>
      <div className="invitations__header">
        <h2 id={titleId} className="invitations__title">
          {t('invitations.pendingTitle')}
        </h2>
        <button type="button" className="button button--primary" onClick={() => setInviting(true)}>
          {t('invitations.invite')}
        </button>
      </div>
      {error && (
        <p className="members__error" role="alert">
          {error}
        </p>
      )}
      {rows.length === 0 ? (
        <p className="members__empty">{t('invitations.empty')}</p>
      ) : (
        <TableScroll label={t('invitations.pendingTitle')}>
          <table className="members__table">
            <thead>
              <tr>
                <th scope="col">{t('invitations.columns.email')}</th>
                <th scope="col">{t('invitations.columns.role')}</th>
                <th scope="col">{t('invitations.columns.createdBy')}</th>
                <th scope="col">{t('invitations.columns.expires')}</th>
                <th scope="col">{t('invitations.columns.status')}</th>
                <th scope="col">
                  <span className="visually-hidden">{t('invitations.columns.actions')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((invitation) => (
                <tr key={invitation.id}>
                  <td>{invitation.email}</td>
                  <td>{roleLabel(invitation.role)}</td>
                  <td>
                    {invitation.created_by
                      ? invitation.created_by.active
                        ? invitation.created_by.name
                        : t('invitations.inactive', { name: invitation.created_by.name })
                      : ''}
                  </td>
                  <td>{date.format(new Date(invitation.expires_at))}</td>
                  <td>{t(STATE_KEYS[invitation.state])}</td>
                  <td className="invitations__actions">
                    {open(invitation) && (
                      <>
                        <button
                          type="button"
                          className="button"
                          aria-label={t('invitations.rotateFor', { email: invitation.email })}
                          onClick={() =>
                            void act(async () =>
                              setRotated(await rotateInvitation(organization.slug, invitation.id)),
                            )
                          }
                        >
                          {t('invitations.rotate')}
                        </button>
                        <button
                          type="button"
                          className="button"
                          aria-label={t('invitations.revokeFor', { email: invitation.email })}
                          onClick={() =>
                            void act(() => revokeInvitation(organization.slug, invitation.id))
                          }
                        >
                          {t('invitations.revoke')}
                        </button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableScroll>
      )}

      {inviting && (
        <InviteDialog onClose={() => setInviting(false)} onCreated={() => void refresh()} />
      )}
      {rotated && (
        <div className="dialog-backdrop">
          <div
            ref={rotatedPanel}
            className="dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby={`${titleId}-new`}
          >
            <h2 id={`${titleId}-new`} className="members__dialog-title">
              {t('invitations.newLinkTitle', { email: rotated.invitation.email })}
            </h2>
            <InvitationLink created={rotated} />
            <div className="dialog__actions">
              <button type="button" className="button" onClick={() => setRotated(null)}>
                {t('invitations.close')}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
