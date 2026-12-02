import { afterEach, describe, expect, it, vi } from 'vitest';

import { copyText, downloadFile, isHttpsUrl, preopenTab } from './openDraft';

function fakeTab() {
  return { closed: false, opener: window, location: { href: 'about:blank' }, close: vi.fn() };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('preopenTab (#75)', () => {
  it('opens a blank tab at once and sends it to the draft later, without an opener', () => {
    const tab = fakeTab();
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);

    const opened = preopenTab();
    expect(open).toHaveBeenCalledWith('about:blank', '_blank');
    expect(opened.blocked).toBe(false);
    expect(tab.location.href).toBe('about:blank');

    expect(opened.navigate('https://outlook.office365.com/owa/?ItemID=1')).toBe(true);
    expect(tab.opener).toBeNull();
    expect(tab.location.href).toBe('https://outlook.office365.com/owa/?ItemID=1');
  });

  it('reports a blocked popup and has nothing to navigate', () => {
    vi.spyOn(window, 'open').mockReturnValue(null);
    const opened = preopenTab();
    expect(opened.blocked).toBe(true);
    expect(opened.navigate('https://outlook.office365.com/owa/')).toBe(false);
    expect(() => opened.close()).not.toThrow();
  });

  it('does not navigate a tab the person already closed', () => {
    const tab = { ...fakeTab(), closed: true };
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    expect(preopenTab().navigate('https://outlook.office365.com/owa/')).toBe(false);
    expect(tab.location.href).toBe('about:blank');
  });

  it('never sends the tab to anything but an https link', () => {
    const tab = fakeTab();
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    const opened = preopenTab();
    for (const url of ['javascript:alert(1)', 'data:text/html,x', 'http://exempel.example', '']) {
      expect(opened.navigate(url)).toBe(false);
    }
    expect(tab.location.href).toBe('about:blank');
    expect(isHttpsUrl('https://outlook.office.com/mail/')).toBe(true);
  });

  it('closes the blank tab when the draft could not be created', () => {
    const tab = fakeTab();
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    preopenTab().close();
    expect(tab.close).toHaveBeenCalledOnce();
  });
});

describe('downloadFile and copyText (#75)', () => {
  it('downloads through a temporary link', () => {
    const clicked: { href: string; download: string }[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push({ href: this.getAttribute('href') ?? '', download: this.download });
    });
    downloadFile('/api/o/exempel/mail/drafts/d1/eml');
    expect(clicked).toEqual([{ href: '/api/o/exempel/mail/drafts/d1/eml', download: '' }]);
    expect(document.querySelector('a[href$="/eml"]')).toBeNull();
  });

  it('copies with the clipboard API and says when it cannot', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    expect(await copyText('Ämne: Hej')).toBe(true);
    expect(writeText).toHaveBeenCalledWith('Ämne: Hej');

    vi.stubGlobal('navigator', {
      clipboard: { writeText: vi.fn().mockRejectedValue(new Error()) },
    });
    expect(await copyText('x')).toBe(false);
    vi.stubGlobal('navigator', {});
    expect(await copyText('x')).toBe(false);
  });
});
