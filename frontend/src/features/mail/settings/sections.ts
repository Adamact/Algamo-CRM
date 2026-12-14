import type { ComponentType } from 'react';

import { ConnectionCard } from '@/features/mail/settings/ConnectionCard';
import {
  ExclusionsSection,
  OrgExclusionsSection,
} from '@/features/mail/settings/ExclusionsSection';
import { MailExplainer } from '@/features/mail/settings/MailExplainer';
import { GmailCard } from '@/features/mail/gmail/GmailCard';
import { ImapCard } from '@/features/mail/imap/ImapCard';
import { FoldersSection } from '@/features/mail/settings/FoldersSection';
import { OpenMethodSection } from '@/features/mail/settings/OpenMethodSection';
import { SyncSection } from '@/features/mail/settings/SyncSection';
import { VisibilitySection } from '@/features/mail/settings/VisibilitySection';
import { CalendarSection } from '@/features/meetings/CalendarSection';

/**
 * The sections of Inställningar → E-post, in order. Later issues append one entry each
 * (sync status #76, signatures, ...), so nobody edits the same JSX.
 */
export const MAIL_SETTINGS_SECTIONS: readonly { id: string; component: ComponentType }[] = [
  { id: 'connection', component: ConnectionCard },
  // "Anslut via IMAP" (#126): any other email host.
  { id: 'imap', component: ImapCard },
  // "Gmail" (#125): read-only metadata sync for Gmail and Google Workspace.
  { id: 'gmail', component: GmailCard },
  { id: 'sync', component: SyncSection },
  { id: 'visibility', component: VisibilitySection },
  { id: 'calendar', component: CalendarSection },
  { id: 'open-method', component: OpenMethodSection },
  { id: 'folders', component: FoldersSection },
  { id: 'exclusions', component: ExclusionsSection },
  { id: 'org-exclusions', component: OrgExclusionsSection },
  { id: 'explainer', component: MailExplainer },
];
