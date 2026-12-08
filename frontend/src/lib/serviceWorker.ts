/**
 * The service worker from the page's side (#133): registration, the "new version"
 * signal and cache cleanup. The worker itself is sw/sw.js; it caches only static files,
 * never pages or API responses.
 */

type Listener = () => void;

const STATIC_CACHE_PREFIX = 'crm-static-';
const updateListeners = new Set<Listener>();
let waiting: ServiceWorker | null = null;

function supported(): boolean {
  return typeof navigator !== 'undefined' && 'serviceWorker' in navigator;
}

/** Called when a new build's worker is installed and waiting; returns the unsubscriber. */
export function onUpdateAvailable(listener: Listener): () => void {
  updateListeners.add(listener);
  if (waiting) listener();
  return () => updateListeners.delete(listener);
}

function announce(worker: ServiceWorker) {
  waiting = worker;
  for (const listener of updateListeners) listener();
}

function track(registration: ServiceWorkerRegistration) {
  // An update found while an older worker controls the page is a new version; the very
  // first install is not.
  if (registration.waiting && navigator.serviceWorker.controller) {
    announce(registration.waiting);
  }
  registration.addEventListener('updatefound', () => {
    const worker = registration.installing;
    worker?.addEventListener('statechange', () => {
      if (worker.state === 'installed' && navigator.serviceWorker.controller) announce(worker);
    });
  });
}

/** Register /sw.js (production builds only). */
export async function registerServiceWorker(): Promise<void> {
  if (!supported() || !import.meta.env.PROD) return;
  try {
    const registration = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
    track(registration);
  } catch {
    // No worker (private mode, blocked): the app works the same, just not installable.
  }
}

/** "Uppdatera": activate the waiting worker, then reload into the new version. */
export function applyUpdate(): void {
  if (!supported() || !waiting) {
    window.location.reload();
    return;
  }
  navigator.serviceWorker.addEventListener('controllerchange', () => window.location.reload(), {
    once: true,
  });
  waiting.postMessage({ type: 'SKIP_WAITING' });
}

/**
 * On sign-out and when switching organization: delete every cache except the static
 * one. The worker keeps no data caches, so this is a safety net against anything that
 * ever stored responses (no data from organization A may show in organization B).
 */
export async function clearRuntimeCaches(): Promise<void> {
  if (supported()) {
    navigator.serviceWorker.controller?.postMessage({ type: 'CLEAR_RUNTIME_CACHES' });
  }
  if (typeof caches === 'undefined') return;
  try {
    const keys = await caches.keys();
    await Promise.all(
      keys.filter((key) => !key.startsWith(STATIC_CACHE_PREFIX)).map((key) => caches.delete(key)),
    );
  } catch {
    // Cache Storage unavailable (e.g. an insecure context): nothing to clear.
  }
}

let currentOrganization: string | null = null;

/**
 * Called whenever an organization's pages are shown: switching from one organization
 * to another clears the runtime caches, so nothing of organization A can show in B.
 */
export function noteOrganization(slug: string): Promise<void> {
  const previous = currentOrganization;
  currentOrganization = slug;
  return previous !== null && previous !== slug ? clearRuntimeCaches() : Promise.resolve();
}

/** For tests. */
export function resetServiceWorkerState(): void {
  waiting = null;
  currentOrganization = null;
  updateListeners.clear();
}

// --- installing ------------------------------------------------------------------------

interface InstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

let installPrompt: InstallPromptEvent | null = null;

/** Keep Chromium's install prompt for "Installera appen" (it fires once, early). */
export function captureInstallPrompt(): void {
  if (typeof window === 'undefined') return;
  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault();
    installPrompt = event as InstallPromptEvent;
  });
  window.addEventListener('appinstalled', () => {
    installPrompt = null;
  });
}

export type InstallMethod = 'installed' | 'prompt' | 'ios' | 'browser';

/** How "Installera appen" can work in this browser. */
export function installMethod(): InstallMethod {
  const standalone =
    window.matchMedia?.('(display-mode: standalone)').matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true;
  if (standalone) return 'installed';
  if (installPrompt) return 'prompt';
  if (/iphone|ipad|ipod/i.test(navigator.userAgent)) return 'ios';
  return 'browser';
}

/** Show Chromium's install dialog; false when there is none to show. */
export async function promptInstall(): Promise<boolean> {
  if (!installPrompt) return false;
  const event = installPrompt;
  installPrompt = null;
  await event.prompt();
  return true;
}
