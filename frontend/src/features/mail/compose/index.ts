/**
 * The compose dialog (#75): `openComposeDialog({ contactId, templateId?, dealId? })` from
 * anywhere in the app (record pages, the Kontaktpersoner table, ⌘K, and the follow-up
 * queue in #92). The CRM prepares the email; the person sends it themselves (R1).
 */
export { ComposeDialog, type ComposeDialogProps } from './ComposeDialog';
export { ComposeDialogHost } from './ComposeHost';
export { closeComposeDialog, type ComposeOptions, openComposeDialog } from './store';
