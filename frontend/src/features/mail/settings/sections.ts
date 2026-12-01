import type { ComponentType } from 'react';

import { ConnectionCard } from '@/features/mail/settings/ConnectionCard';
import { MailExplainer } from '@/features/mail/settings/MailExplainer';
import { SyncSection } from '@/features/mail/settings/SyncSection';

/**
 * The sections of Inställningar → E-post, in order. Later issues append one entry each
 * (sync status #76, signatures, ...), so nobody edits the same JSX.
 */
export const MAIL_SETTINGS_SECTIONS: readonly { id: string; component: ComponentType }[] = [
  { id: 'connection', component: ConnectionCard },
  { id: 'sync', component: SyncSection },
  { id: 'explainer', component: MailExplainer },
];
