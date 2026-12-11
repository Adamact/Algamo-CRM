import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router';

import type { OverdueByMember } from '@/api/dashboard';
import { formatCount } from '@/lib/format';
import { usePermission } from '@/org/usePermission';
import { handoverPath } from '@/pages/settings/members/paths';

import { followUpsUrl } from './urlState';

interface OverdueByMemberTableProps {
  data: OverdueByMember | undefined;
  slug: string;
}

/**
 * Försenade uppföljningar per användare (#97), visible to every member: the counts of
 * Följ upp idag per member, most overdue first. A row opens Följ upp idag for that member
 * with Försenade expanded; admins also get "Överlämna ansvar" (#31).
 */
export function OverdueByMemberTable({ data, slug }: OverdueByMemberTableProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const headingId = useId();
  const canHandOver = usePermission('handover.any');

  function body() {
    if (data === undefined) return <p>{t('common.loading')}</p>;
    if (data.members.length === 0) {
      return <p className="dashboard-empty">{t('dashboard.overdue.empty')}</p>;
    }
    return (
      <div
        className="dashboard-table__scroll"
        // Scrolls sideways on a phone: focusable so the keyboard can scroll it too.
        role="group"
        aria-labelledby={headingId}
        tabIndex={0}
      >
        <table className="dashboard-table">
          <thead>
            <tr>
              <th scope="col">{t('dashboard.overdue.user')}</th>
              <th scope="col">{t('dashboard.overdue.overdue')}</th>
              <th scope="col">{t('dashboard.overdue.oldest')}</th>
              <th scope="col">{t('dashboard.overdue.today')}</th>
              <th scope="col">{t('dashboard.overdue.overdueTasks')}</th>
              {canHandOver && (
                <th scope="col">
                  <span className="visually-hidden">{t('dashboard.overdue.actions')}</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {data.members.map((member) => {
              const href = followUpsUrl(slug, member.user_id, true);
              return (
                <tr
                  key={member.user_id}
                  className="dashboard-table__row--link"
                  // The name is the link for keyboards and screen readers; the row is a
                  // bigger target for the mouse.
                  onClick={(event) => {
                    if ((event.target as HTMLElement).closest('a')) return;
                    void navigate(href);
                  }}
                >
                  <th scope="row">
                    <Link to={href}>{member.name}</Link>
                    {!member.active && (
                      <span className="dashboard-tag">{t('dashboard.overdue.inactive')}</span>
                    )}
                  </th>
                  <td>{formatCount(member.overdue)}</td>
                  <td>
                    {member.oldest_working_days === null
                      ? '–'
                      : formatCount(member.oldest_working_days)}
                  </td>
                  <td>{formatCount(member.today)}</td>
                  <td>{formatCount(member.overdue_tasks)}</td>
                  {canHandOver && (
                    <td>
                      <Link
                        to={handoverPath(slug, member.user_id)}
                        aria-label={t('dashboard.overdue.handoverFrom', { name: member.name })}
                      >
                        {t('dashboard.overdue.handover')}
                      </Link>
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    );
  }

  return (
    <section className="dashboard-card" aria-labelledby={headingId}>
      <header className="dashboard-card__header">
        <h2 id={headingId} className="dashboard-card__title">
          {t('dashboard.overdue.title')}
        </h2>
      </header>
      {body()}
    </section>
  );
}
