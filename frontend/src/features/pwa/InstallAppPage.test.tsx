import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { InstallAppPage } from '@/features/pwa/InstallAppPage';
import { captureInstallPrompt } from '@/lib/serviceWorker';
import '@/i18n';

const userAgent = navigator.userAgent;

function setUserAgent(value: string) {
  Object.defineProperty(navigator, 'userAgent', { configurable: true, value });
}

afterEach(() => setUserAgent(userAgent));

describe('InstallAppPage (#133)', () => {
  it('tells iPhone users to use Dela', () => {
    setUserAgent('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1');
    render(<InstallAppPage />);
    expect(screen.getByText('Tryck på Dela och välj Lägg till på hemskärmen.')).toBeInTheDocument();
  });

  it('offers the browser install prompt on Chromium', async () => {
    captureInstallPrompt();
    render(<InstallAppPage />);
    const prompt = vi.fn(async () => undefined);
    const event = Object.assign(new Event('beforeinstallprompt', { cancelable: true }), {
      prompt,
      userChoice: Promise.resolve({ outcome: 'accepted' }),
    });
    act(() => {
      window.dispatchEvent(event);
    });

    fireEvent.click(screen.getByRole('button', { name: 'Installera appen' }));
    expect(event.defaultPrevented).toBe(true);
    await waitFor(() => expect(prompt).toHaveBeenCalled());
  });
});
