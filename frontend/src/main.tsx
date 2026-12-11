import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import '@/i18n';
import { App } from '@/App';
import { captureInstallPrompt, registerServiceWorker } from '@/lib/serviceWorker';
import { applyRememberedUiFont } from '@/lib/uiFont';

import '@/styles/tokens.css';
import '@/styles/base.css';

const root = document.getElementById('root');
if (!root) {
  throw new Error('Root element #root not found');
}

// Inställningar → Utseende: this device's last font before anything is drawn (no flash);
// RequireSession applies the account's font once the session has loaded.
applyRememberedUiFont();

// Installable app (#133): static files only are cached, never data.
captureInstallPrompt();
void registerServiceWorker();

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
