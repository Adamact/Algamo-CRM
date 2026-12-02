/**
 * Opening a prepared email outside the CRM (#75): the Outlook draft in a new tab, the
 * .eml download, the mailto link and the clipboard. The CRM itself never sends (R1).
 */

export interface PreopenedTab {
  /** The browser refused the new tab (popup blocker). */
  blocked: boolean;
  /** Send the tab to `url`; false when there is no tab to send (blocked or closed). */
  navigate: (url: string) => boolean;
  close: () => void;
}

/** Only real web links are ever opened: never `javascript:` or `data:`. */
export function isHttpsUrl(url: string): boolean {
  try {
    return new URL(url).protocol === 'https:';
  } catch {
    return false;
  }
}

/**
 * Open a blank tab **synchronously in the click handler**, before any `await`: browsers
 * block `window.open` once the click's user activation is gone. `noopener` would make
 * `window.open` return null, so the opener is cut by hand before the tab navigates.
 */
export function preopenTab(): PreopenedTab {
  const tab = window.open('about:blank', '_blank');
  return {
    blocked: tab === null,
    navigate(url) {
      if (tab === null || tab.closed || !isHttpsUrl(url)) return false;
      tab.opener = null;
      tab.location.href = url;
      return true;
    },
    close() {
      if (tab !== null && !tab.closed) tab.close();
    },
  };
}

/** Download a same-origin file (the .eml) without leaving the page. */
export function downloadFile(url: string): void {
  const link = document.createElement('a');
  link.href = url;
  link.download = '';
  link.rel = 'noopener';
  document.body.appendChild(link);
  link.click();
  link.remove();
}

/** Hand a `mailto:` link to the person's own mail program. */
export function openMailto(url: string): void {
  if (url.startsWith('mailto:')) window.location.href = url;
}

/** Copy text; false where the clipboard API is missing or refuses. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (!navigator.clipboard) return false;
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
