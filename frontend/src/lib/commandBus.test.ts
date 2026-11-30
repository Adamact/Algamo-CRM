import { describe, expect, it, vi } from 'vitest';

import {
  isCommandMenuShortcut,
  isMacPlatform,
  onOpenCommandMenu,
  openCommandMenu,
} from '@/lib/commandBus';

describe('commandBus', () => {
  it('delivers openCommandMenu to subscribers until they unsubscribe', () => {
    const handler = vi.fn();
    const unsubscribe = onOpenCommandMenu(handler);

    openCommandMenu();
    unsubscribe();
    openCommandMenu();

    expect(handler).toHaveBeenCalledTimes(1);
  });

  it.each([
    [{ key: 'k', ctrlKey: true }, true],
    [{ key: 'K', metaKey: true }, true],
    [{ key: 'k' }, false],
    [{ key: 'k', ctrlKey: true, shiftKey: true }, false],
    [{ key: 'j', ctrlKey: true }, false],
    [{ key: 'k', ctrlKey: true, isComposing: true }, false],
  ])('recognizes the shortcut %o: %s', (init, expected) => {
    expect(isCommandMenuShortcut(new KeyboardEvent('keydown', init))).toBe(expected);
  });

  it.each([
    [{ userAgentData: { platform: 'macOS' }, platform: '' }, true],
    [{ platform: 'MacIntel' }, true],
    [{ platform: 'Win32' }, false],
    [{ userAgentData: { platform: 'Windows' }, platform: 'MacIntel' }, false],
  ])('detects macOS from %o', (nav, expected) => {
    expect(isMacPlatform(nav as unknown as Navigator)).toBe(expected);
  });
});
