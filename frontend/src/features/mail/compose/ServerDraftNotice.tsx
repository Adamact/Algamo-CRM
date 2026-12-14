import { useTranslation } from 'react-i18next';

/** The answer for a draft in an IMAP mailbox's Drafts folder (#126): nothing to open here. */
export function isServerDraftNoLink(result: { kind?: string; open_method?: string }): boolean {
  return result.kind === 'server_draft_no_link' || result.open_method === 'imap_draft';
}

interface ServerDraftNoticeProps {
  /** "Öppna som nytt mejl i stället": null when the text is too long for a link. */
  mailtoUrl: string | null | undefined;
}

/**
 * "Utkastet ligger i mappen Utkast i ditt e-postprogram – öppna det där och tryck Skicka"
 * (#126). IMAP has no link to a draft, and some mail programs show a new draft only after
 * the folder is refreshed; the mailto link is the way out when it does not show up.
 */
export function ServerDraftNotice({ mailtoUrl }: ServerDraftNoticeProps) {
  const { t } = useTranslation();
  return (
    <>
      <p>{t('mail.imap.draftCreated')}</p>
      <p className="compose__hint">{t('mail.imap.refreshHint')}</p>
      {mailtoUrl && mailtoUrl.startsWith('mailto:') && (
        <a href={mailtoUrl}>{t('mail.imap.mailtoFallback')}</a>
      )}
    </>
  );
}
