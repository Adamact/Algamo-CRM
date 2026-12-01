import { CheckSquare, ListTodo } from 'lucide-react';

import { registerCommands } from '@/components/command-menu/registry';

import { openTaskDialog } from './taskStore';

/** ⌘K (#10): Ny uppgift (prefilled with the open record) and Gå till Mina uppgifter. */
export function registerTaskCommands(): () => void {
  return registerCommands([
    {
      id: 'navigate.tasks',
      labelKey: 'commandMenu.commands.goTasks',
      group: 'navigate',
      keywords: ['uppgift', 'uppgifter', 'att göra', 'todo'],
      icon: ListTodo,
      availability: 'global',
      run: (ctx) => ctx.navigate(ctx.orgPath('/uppgifter')),
    },
    {
      id: 'create.task',
      labelKey: 'commandMenu.commands.newTask',
      group: 'create',
      keywords: ['uppgift', 'att göra', 'påminnelse', 'todo'],
      icon: CheckSquare,
      availability: 'global',
      isVisible: (ctx) => ctx.can('records.write'),
      run: () => openTaskDialog(),
    },
  ]);
}
