import { Mail } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { RecordRow } from '@/api/records';
import { registerCommands } from '@/components/command-menu/registry';
import { BounceChip } from '@/features/mail/BounceChip';
import { PendingDraftChip } from '@/features/mail/PendingDraftChip';
import { registerRecordHeaderAction } from '@/features/record-page/recordTabs';
import { Can } from '@/org/Can';

import { type ComposeOptions, openComposeDialog } from './store';

function linkedId(value: unknown): string | undefined {
  const id = (value as { id?: unknown } | null | undefined)?.id;
  return typeof id === 'string' ? id : undefined;
}

/** What **Skriv e-post** opens from each record page. */
export function composeOptionsFor(entity: string, record: RecordRow): ComposeOptions {
  if (entity === 'person') return { contactId: record.id };
  if (entity === 'company') return { companyId: record.id };
  // A deal: its contact person, else one of its company's contacts.
  return {
    dealId: record.id,
    contactId: linkedId(record.primary_contact),
    companyId: linkedId(record.company),
  };
}

/** **Skriv e-post**: members who can edit records; not on a record in the Papperskorg. */
export function ComposeButton({ options }: { options: ComposeOptions }) {
  const { t } = useTranslation();
  return (
    <Can permission="records.write">
      <button type="button" className="button" onClick={() => openComposeDialog(options)}>
        {t('mail.compose.action')}
      </button>
    </Can>
  );
}

registerRecordHeaderAction({
  id: 'compose-email',
  entityTypes: ['person', 'company', 'deal'],
  render: ({ entity, record }) =>
    record.deleted_at ? null : <ComposeButton options={composeOptionsFor(entity, record)} />,
});

// **Utkast – ej skickat ännu** with **Markera som skickat** on the contact page (#81).
registerRecordHeaderAction({
  id: 'pending-drafts',
  entityTypes: ['person'],
  render: ({ record }) => (record.deleted_at ? null : <PendingDraftChip contactId={record.id} />),
});

// **E-postadressen studsade** on the contact page (#82).
registerRecordHeaderAction({
  id: 'bounce-chip',
  entityTypes: ['person'],
  render: ({ record }) => (record.deleted_at ? null : <BounceChip contactId={record.id} />),
});

// ⌘K **Skriv e-post till…**: the open contact, a contact of the open company, or a search.
registerCommands([
  {
    id: 'mail.compose',
    labelKey: 'commandMenu.commands.composeEmail',
    group: 'create',
    keywords: ['mejl', 'mail', 'e-post', 'epost', 'utkast', 'outlook', 'skriv', 'kontakta'],
    icon: Mail,
    availability: 'global',
    isVisible: (ctx) => ctx.can('records.write'),
    run: (ctx) => {
      const record = ctx.record;
      if (record?.entityType === 'person') openComposeDialog({ contactId: record.id });
      else if (record?.entityType === 'company') openComposeDialog({ companyId: record.id });
      else if (record?.entityType === 'deal') openComposeDialog({ dealId: record.id });
      else openComposeDialog();
    },
  },
]);
