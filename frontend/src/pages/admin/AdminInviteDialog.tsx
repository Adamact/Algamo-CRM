import { useQuery } from '@tanstack/react-query';
import { type FormEvent, useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';
import { fetchAdminOrganizations } from '@/api/adminOrganizations';
import { type AdminCreatedInvitation, adminInvite } from '@/api/adminUsers';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { type Role, roleDescription, roleLabel, ROLES } from '@/org/roles';
import { InvitationLinkView } from '@/pages/settings/members/InvitationLink';

import '@/components/records/records.css';
import '@/pages/settings/members/members.css';

interface AdminInviteDialogProps {
  /** Prefilled when opened from a user's row ("Lägg till i organisation"). */
  email?: string;
  name?: string;
  /** Preselected when opened from an organization's row. */
  organizationId?: string;
  onClose: () => void;
  onCreated: () => void;
}

/**
 * The platform admin's "Ny användare" / "Lägg till i organisation": an address, an
 * organization and a role give an invitation link. A new address creates its account
 * when the link is opened; an existing account signs in and joins. Nothing is sent (R1).
 */
export function AdminInviteDialog({
  email: initialEmail = '',
  name,
  organizationId,
  onClose,
  onCreated,
}: AdminInviteDialogProps) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const ids = { title: useId(), email: useId(), org: useId(), message: useId() };
  const organizations = useQuery({
    queryKey: ['admin', 'organizations'],
    queryFn: fetchAdminOrganizations,
  });
  const [email, setEmail] = useState(initialEmail);
  const [orgId, setOrgId] = useState(organizationId ?? '');
  const [selected, setSelected] = useState<Role>('member');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingFor, setPendingFor] = useState<string | null>(null);
  const [created, setCreated] = useState<AdminCreatedInvitation | null>(null);

  const choices = (organizations.data?.organizations ?? []).filter((org) => !org.archived);

  async function submit(replace = false) {
    setBusy(true);
    setError(null);
    try {
      const result = await adminInvite(orgId, {
        email,
        role: selected,
        message: message.trim() || undefined,
        require_email_match: true,
        replace,
      });
      setCreated(result);
      setPendingFor(null);
      onCreated();
    } catch (caught) {
      const address = caught instanceof ApiError ? String(caught.details.email ?? email) : email;
      if (caught instanceof ApiError && caught.code === 'pending_invitation') {
        setPendingFor(address);
      } else if (caught instanceof ApiError && caught.code === 'already_member') {
        setError(t('invitations.alreadyMember', { email: address }));
      } else if (caught instanceof ApiError && caught.code === 'too_many_invitations') {
        setError(t('invitations.tooMany'));
      } else {
        setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
      }
    } finally {
      setBusy(false);
    }
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submit();
  }

  const title = name ? t('adminInvite.titleFor', { name }) : t('adminInvite.title');

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog invite-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={ids.title}
      >
        <h2 id={ids.title} className="members__dialog-title">
          {title}
        </h2>
        {created ? (
          <>
            <p className="members__hint">
              {t('adminInvite.created', {
                email: created.invitation.email,
                org: created.organization.name,
                role: roleLabel(created.invitation.role),
              })}
            </p>
            <InvitationLinkView
              created={{ invitation: created.invitation, url: created.url }}
              organizationName={created.organization.name}
              timeZone={created.organization.time_zone}
            />
            <div className="dialog__actions">
              <button type="button" className="button" onClick={onClose}>
                {t('invitations.close')}
              </button>
            </div>
          </>
        ) : (
          <form onSubmit={onSubmit} className="invite-dialog__form" noValidate>
            <p className="members__hint">{t('adminInvite.hint')}</p>
            <label htmlFor={ids.email}>{t('invitations.email')}</label>
            <input
              id={ids.email}
              type="email"
              required
              autoComplete="off"
              value={email}
              readOnly={Boolean(initialEmail)}
              onChange={(event) => setEmail(event.target.value)}
            />
            <label htmlFor={ids.org}>{t('adminInvite.organization')}</label>
            <select
              id={ids.org}
              required
              value={orgId}
              disabled={Boolean(organizationId)}
              onChange={(event) => setOrgId(event.target.value)}
            >
              <option value="" disabled>
                {organizations.isPending ? t('adminInvite.loading') : t('adminInvite.choose')}
              </option>
              {choices.map((org) => (
                <option key={org.id} value={org.id}>
                  {org.name}
                </option>
              ))}
            </select>
            {organizations.isSuccess && choices.length === 0 && (
              <p className="members__warning">{t('adminInvite.noOrganizations')}</p>
            )}
            <fieldset className="members__roles">
              <legend>{t('invitations.role')}</legend>
              {ROLES.map((option) => (
                <label key={option} className="members__role-option">
                  <input
                    type="radio"
                    name="admin-invite-role"
                    value={option}
                    checked={selected === option}
                    onChange={() => setSelected(option)}
                  />
                  <span>
                    <strong>{roleLabel(option)}</strong>
                    <span className="members__role-description">{roleDescription(option)}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            <label htmlFor={ids.message}>{t('invitations.message')}</label>
            <textarea
              id={ids.message}
              maxLength={500}
              rows={2}
              value={message}
              onChange={(event) => setMessage(event.target.value)}
            />
            {pendingFor && (
              <p className="members__warning" role="alert">
                {t('invitations.pending', { email: pendingFor })}
              </p>
            )}
            {error && (
              <p className="members__error" role="alert">
                {error}
              </p>
            )}
            <div className="dialog__actions">
              <button type="button" className="button" onClick={onClose}>
                {t('invitations.cancel')}
              </button>
              {pendingFor ? (
                <button
                  type="button"
                  className="button button--primary"
                  disabled={busy}
                  onClick={() => void submit(true)}
                >
                  {t('invitations.replace')}
                </button>
              ) : (
                <button
                  type="submit"
                  className="button button--primary"
                  disabled={busy || !email.includes('@') || !orgId}
                >
                  {t('invitations.create')}
                </button>
              )}
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
