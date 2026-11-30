import {
  BellRing,
  Building2,
  Handshake,
  LogOut,
  Plus,
  Settings,
  Trash2,
  Users,
} from 'lucide-react';

import type { Command } from '@/components/command-menu/registry';

/** Disabled until the KUN epic adds the forms (shown with "Kommer snart"). */
const comingSoon = { isEnabled: () => false, disabledHintKey: 'common.comingSoon' } as const;

/**
 * The commands every signed-in user has. Keywords are Swedish synonyms people type
 * ("kund", "sponsor", "deal", …); matching ignores case and diacritics.
 */
export const DEFAULT_COMMANDS: Command[] = [
  {
    id: 'navigate.companies',
    labelKey: 'commandMenu.commands.goCompanies',
    group: 'navigate',
    keywords: ['kund', 'kunder', 'bolag', 'sponsor', 'partner', 'organisation'],
    icon: Building2,
    availability: 'global',
    run: (ctx) => ctx.navigate(ctx.orgPath('/companies')),
  },
  {
    id: 'navigate.people',
    labelKey: 'commandMenu.commands.goPeople',
    group: 'navigate',
    keywords: ['kontakt', 'kontakter', 'person', 'personer'],
    icon: Users,
    availability: 'global',
    run: (ctx) => ctx.navigate(ctx.orgPath('/people')),
  },
  {
    id: 'navigate.deals',
    labelKey: 'commandMenu.commands.goDeals',
    group: 'navigate',
    keywords: ['deal', 'deals', 'affär', 'pipeline', 'offert'],
    icon: Handshake,
    availability: 'global',
    run: (ctx) => ctx.navigate(ctx.orgPath('/deals')),
  },
  {
    id: 'navigate.followUps',
    labelKey: 'commandMenu.commands.goFollowUps',
    group: 'navigate',
    keywords: ['påminnelse', 'påminnelser', 'att göra', 'följ upp'],
    icon: BellRing,
    availability: 'global',
    run: (ctx) => ctx.navigate(ctx.orgPath('/follow-ups')),
  },
  {
    id: 'navigate.trash',
    labelKey: 'commandMenu.commands.goTrash',
    group: 'navigate',
    keywords: ['papperskorg', 'borttaget', 'raderat', 'återställ', 'trash'],
    icon: Trash2,
    availability: 'global',
    isVisible: (ctx) => ctx.can('trash.read_own'),
    run: (ctx) => ctx.navigate(ctx.orgPath('/trash')),
  },
  {
    id: 'navigate.settings',
    labelKey: 'commandMenu.commands.goSettings',
    group: 'navigate',
    keywords: ['inställning', 'konto', 'profil'],
    icon: Settings,
    availability: 'global',
    run: (ctx) => ctx.navigate(ctx.orgPath('/settings')),
  },
  {
    id: 'create.company',
    labelKey: 'commandMenu.commands.newCompany',
    group: 'create',
    keywords: ['kund', 'bolag', 'skapa', 'lägg till'],
    icon: Plus,
    availability: 'global',
    ...comingSoon,
    run: () => undefined,
  },
  {
    id: 'create.person',
    labelKey: 'commandMenu.commands.newPerson',
    group: 'create',
    keywords: ['kontakt', 'skapa', 'lägg till'],
    icon: Plus,
    availability: 'global',
    ...comingSoon,
    run: () => undefined,
  },
  {
    id: 'create.deal',
    labelKey: 'commandMenu.commands.newDeal',
    group: 'create',
    keywords: ['deal', 'affär', 'skapa', 'lägg till'],
    icon: Plus,
    availability: 'global',
    ...comingSoon,
    run: () => undefined,
  },
  {
    id: 'other.signOut',
    labelKey: 'commandMenu.commands.signOut',
    group: 'other',
    keywords: ['logga ut', 'sign out', 'logout'],
    icon: LogOut,
    availability: 'global',
    run: (ctx) => ctx.logout(),
  },
];
