import {
  CopyCheck,
  Download,
  Link2,
  NotebookPen,
  Plus,
  Star,
  StarOff,
  Trash2,
  Upload,
} from 'lucide-react';

import { type Command, registerCommands } from '@/components/command-menu/registry';

import { requestPersonErasure } from '@/features/gdpr/ErasePersonButton';
import { canRequestViewExport, requestViewExport } from '@/features/export/viewExportRequests';
import { requestPersonalDataExport } from '@/features/gdpr/ExportPersonalDataButton';

import { openCreateDialog } from './createDialogs';

const canWrite: Command['isVisible'] = (ctx) => ctx.can('records.write');

/**
 * ⌘K commands of the Kunder epic (#51): the create commands (hidden for Läsare; the API
 * refuses them anyway) and the commands for the open record page.
 */
export const KUNDER_COMMANDS: Command[] = [
  {
    id: 'navigate.retention',
    labelKey: 'commandMenu.commands.goRetention',
    group: 'navigate',
    keywords: ['gallring', 'gallra', 'gdpr', 'lagringstid', 'inaktiva', 'rensa'],
    icon: Trash2,
    availability: 'global',
    isVisible: (ctx) => ctx.can('gdpr.erase'),
    run: (ctx) => ctx.navigate(ctx.orgPath('/settings/privacy/retention')),
  },
  {
    id: 'list.export',
    labelKey: 'commandMenu.commands.exportView',
    group: 'other',
    keywords: ['exportera', 'excel', 'csv', 'ladda ner', 'vy'],
    icon: Download,
    availability: 'global',
    isVisible: (ctx) => ctx.can('export') && canRequestViewExport(),
    run: () => requestViewExport(),
  },
  {
    id: 'navigate.duplicates',
    labelKey: 'commandMenu.commands.findDuplicates',
    group: 'navigate',
    keywords: ['dubbletter', 'dubblett', 'slå ihop', 'sammanfoga', 'städa', 'samma'],
    icon: CopyCheck,
    availability: 'global',
    run: (ctx) => ctx.navigate(ctx.orgPath('/dubbletter')),
  },
  {
    id: 'create.import',
    labelKey: 'commandMenu.commands.importRecords',
    group: 'create',
    keywords: ['import', 'excel', 'csv', 'ladda upp', 'fil', 'outlook', 'kontakter'],
    icon: Upload,
    availability: 'global',
    isVisible: (ctx) => ctx.can('import'),
    run: (ctx) => ctx.navigate(ctx.orgPath('/importera')),
  },
  {
    id: 'create.company',
    labelKey: 'commandMenu.commands.newCompany',
    group: 'create',
    keywords: ['kund', 'bolag', 'skapa', 'lägg till'],
    icon: Plus,
    availability: 'global',
    isVisible: canWrite,
    run: () => openCreateDialog('company'),
  },
  {
    id: 'create.person',
    labelKey: 'commandMenu.commands.newPerson',
    group: 'create',
    keywords: ['kontakt', 'skapa', 'lägg till'],
    icon: Plus,
    availability: 'global',
    isVisible: canWrite,
    run: () => openCreateDialog('person'),
  },
  {
    id: 'create.quickAdd',
    labelKey: 'commandMenu.commands.quickAdd',
    group: 'create',
    keywords: ['snabb', 'signatur', 'linkedin', 'kontakt', 'klistra in'],
    icon: Plus,
    availability: 'global',
    isVisible: canWrite,
    run: () => openCreateDialog('quickAdd'),
  },
  {
    id: 'create.deal',
    labelKey: 'commandMenu.commands.newDeal',
    group: 'create',
    keywords: ['deal', 'affär', 'skapa', 'lägg till'],
    icon: Plus,
    availability: 'global',
    isVisible: canWrite,
    run: () => openCreateDialog('deal'),
  },
  {
    id: 'record.copyLink',
    labelKey: 'commandMenu.commands.copyLink',
    group: 'record',
    keywords: ['länk', 'url', 'dela', 'kopiera'],
    icon: Link2,
    availability: 'object',
    run: (ctx) => ctx.record?.copyLink(),
  },
  {
    id: 'record.exportPersonalData',
    labelKey: 'commandMenu.commands.exportPersonalData',
    group: 'record',
    keywords: ['gdpr', 'registerutdrag', 'personuppgifter', 'utdrag'],
    icon: Link2,
    availability: 'object',
    isVisible: (ctx) => ctx.record?.entityType === 'person' && ctx.can('records.export'),
    run: () => requestPersonalDataExport(),
  },
  {
    id: 'record.erasePerson',
    labelKey: 'commandMenu.commands.erasePerson',
    group: 'record',
    keywords: ['gdpr', 'radera', 'radering', 'glömd', 'ta bort permanent'],
    icon: Trash2,
    availability: 'object',
    isVisible: (ctx) => ctx.record?.entityType === 'person' && ctx.can('gdpr.erase'),
    run: () => requestPersonErasure(),
  },
  {
    id: 'record.newNote',
    labelKey: 'commandMenu.commands.newNote',
    group: 'record',
    keywords: ['anteckning', 'notering', 'skriv'],
    icon: NotebookPen,
    availability: 'object',
    isVisible: canWrite,
    run: (ctx) => ctx.record?.newNote(),
  },
  {
    id: 'record.addFavorite',
    labelKey: 'commandMenu.commands.addFavorite',
    group: 'record',
    keywords: ['favorit', 'stjärna', 'spara'],
    icon: Star,
    availability: 'object',
    isVisible: (ctx) => ctx.record !== null && !ctx.record.isFavorite,
    run: (ctx) => ctx.record?.toggleFavorite(),
  },
  {
    id: 'record.removeFavorite',
    labelKey: 'commandMenu.commands.removeFavorite',
    group: 'record',
    keywords: ['favorit', 'stjärna'],
    icon: StarOff,
    availability: 'object',
    isVisible: (ctx) => ctx.record !== null && ctx.record.isFavorite,
    run: (ctx) => ctx.record?.toggleFavorite(),
  },
];

export function registerKunderCommands(): () => void {
  return registerCommands(KUNDER_COMMANDS);
}
