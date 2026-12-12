import { type FormEvent, useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useFocusTrap } from '@/lib/useFocusTrap';
import { createInvitation, type InvitationWithLink } from '@/api/invitations';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { isOwnerRole, type Role, roleDescription, roleLabel, ROLES } from '@/org/roles';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';
import { InvitationLink } from '@/pages/settings/members/InvitationLink';

import '@/components/records/records.css';

interface InviteDialogProps {
  onClose: () => void;
  onCreated: () => void;
}

/** "Bjud in medlem": e-mail, role, email match and an optional message; then the link. */
export function InviteDialog({ onClose, onCreated }: InviteDialogProps) {
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canGrantOwner = usePermission('members.manage_owners');
  const ids = { title: useId(), email: useId(), message: useId() };
  const [email, setEmail] = useState('');
  const [selected, setSelected] = useState<Role>('member');
  const [requireMatch, setRequireMatch] = useState(true);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingFor, setPendingFor] = useState<string | null>(null);
  const [created, setCreated] = useState<InvitationWithLink | null>(null);

  async function submit(replace = false) {
    setBusy(true);
    setError(null);
    try {
      const result = await createInvitation(organization.slug, {
        email,
        role: selected,
        message: message.trim() || undefined,
        require_email_match: requireMatch,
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
          {t('invitations.dialogTitle')}
        </h2>
        {created ? (
          <>
            <InvitationLink created={created} />
            <div className="dialog__actions">
              <button type="button" className="button" onClick={onClose}>
                {t('invitations.close')}
              </button>
            </div>
          </>
        ) : (
          <form onSubmit={onSubmit} className="invite-dialog__form" noValidate>
            <label htmlFor={ids.email}>{t('invitations.email')}</label>
            <input
              id={ids.email}
              type="email"
              required
              autoComplete="off"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
            <fieldset className="members__roles">
              <legend>{t('invitations.role')}</legend>
              {ROLES.map((option) => (
                <label key={option} className="members__role-option">
                  <input
                    type="radio"
                    name="invite-role"
                    value={option}
                    checked={selected === option}
                    disabled={isOwnerRole(option) && !canGrantOwner}
                    onChange={() => setSelected(option)}
                  />
                  <span>
                    <strong>{roleLabel(option)}</strong>
                    <span className="members__role-description">{roleDescription(option)}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            <label className="members__role-option">
              <input
                type="checkbox"
                checked={requireMatch}
                onChange={(event) => setRequireMatch(event.target.checked)}
              />
              <span>{t('invitations.requireMatch')}</span>
            </label>
            <label htmlFor={ids.message}>{t('invitations.message')}</label>
            <textarea
              id={ids.message}
              maxLength={500}
              rows={3}
              value={message}
              aria-describedby={`${ids.message}-hint`}
              onChange={(event) => setMessage(event.target.value)}
            />
            <span id={`${ids.message}-hint`} className="members__hint">
              {t('invitations.messageHint')}
            </span>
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
                <button type="submit" className="button button--primary" disabled={busy || !email}>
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
