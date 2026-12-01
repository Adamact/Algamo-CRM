import { useTranslation } from 'react-i18next';
import { NavLink } from 'react-router';

/** The platform admin's pages: Organisationer and Användare. */
export function AdminNav() {
  const { t } = useTranslation();
  return (
    <nav className="admin__nav" aria-label={t('admin.nav.label')}>
      <NavLink to="/admin/organizations" className="admin__nav-link">
        {t('admin.nav.organizations')}
      </NavLink>
      <NavLink to="/admin/users" className="admin__nav-link">
        {t('admin.nav.users')}
      </NavLink>
    </nav>
  );
}
