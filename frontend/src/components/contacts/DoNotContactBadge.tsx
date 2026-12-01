import { useTranslation } from 'react-i18next';

import './privacy.css';

/** "Kontakta inte" (#111): next to a contact's name in tables, cards and record pages. */
export function DoNotContactBadge() {
  const { t } = useTranslation();
  return <span className="do-not-contact-badge">{t('fields.person.do_not_contact.label')}</span>;
}
