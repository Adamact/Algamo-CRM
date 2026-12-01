import { Check, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';

/** "Vad kan Älgamo CRM göra?": what connecting allows, and that it never sends (R1). */
export function MailExplainer() {
  const { t } = useTranslation();
  return (
    <section className="mail-settings__explainer" aria-labelledby="mail-explainer-title">
      <h2 id="mail-explainer-title">{t('mail.connect.explainer.title')}</h2>
      <ul>
        <li>
          <Check aria-hidden="true" size={16} />
          {t('mail.connect.explainer.drafts')}
        </li>
        <li>
          <Check aria-hidden="true" size={16} />
          {t('mail.connect.explainer.read')}
        </li>
        <li className="mail-settings__never">
          <X aria-hidden="true" size={16} />
          {t('mail.connect.explainer.neverSend')}
        </li>
      </ul>
    </section>
  );
}
