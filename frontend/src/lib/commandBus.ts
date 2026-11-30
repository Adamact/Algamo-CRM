/**
 * A tiny event bus for app-wide commands. The shell dispatches `openCommandMenu` (the
 * "Sök" button, ⌘K / Ctrl+K); the command menu (#10) listens for it.
 */
const bus = new EventTarget();

export const OPEN_COMMAND_MENU = 'openCommandMenu';

export function openCommandMenu(): void {
  bus.dispatchEvent(new Event(OPEN_COMMAND_MENU));
}

/** Subscribe; returns the unsubscribe function (use it as an effect cleanup). */
export function onOpenCommandMenu(handler: () => void): () => void {
  bus.addEventListener(OPEN_COMMAND_MENU, handler);
  return () => bus.removeEventListener(OPEN_COMMAND_MENU, handler);
}

/** ⌘K on macOS, Ctrl+K elsewhere. Ignored while an IME composition is active. */
export function isCommandMenuShortcut(event: KeyboardEvent): boolean {
  if (event.isComposing || event.altKey || event.shiftKey) return false;
  return (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k';
}

interface NavigatorWithUAData extends Navigator {
  userAgentData?: { platform?: string };
}

export function isMacPlatform(nav: Navigator = navigator): boolean {
  const platform = (nav as NavigatorWithUAData).userAgentData?.platform ?? nav.platform ?? '';
  return /mac|iphone|ipad/i.test(platform);
}
