// @vitest-environment node
/**
 * The service worker (#133), run against a fake worker scope: only static files are
 * ever cached; pages and the API always go to the network.
 */
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

import { describe, expect, it, vi } from 'vitest';

import { renderServiceWorker } from './build.ts';

const ORIGIN = 'https://crm.example.test';
const SOURCE = renderServiceWorker(readFileSync(new URL('./sw.js', import.meta.url), 'utf8'), [
  '/assets/index-abc123.js',
  '/assets/index-def456.css',
  '/index.html',
]);

type Handler = (event: unknown) => void;

function loadWorker() {
  const handlers: Record<string, Handler> = {};
  const stores = new Map<string, Map<string, string>>();
  const caches = {
    open: vi.fn(async (name: string) => {
      const store = stores.get(name) ?? new Map<string, string>();
      stores.set(name, store);
      return {
        addAll: async (paths: string[]) => paths.forEach((p) => store.set(p, `cached ${p}`)),
      };
    }),
    keys: vi.fn(async () => [...stores.keys()]),
    delete: vi.fn(async (name: string) => stores.delete(name)),
    match: vi.fn(async (path: string) => {
      for (const store of stores.values()) if (store.has(path)) return store.get(path);
      return undefined;
    }),
  };
  const fetchMock = vi.fn(async (request: { url: string }) => `network ${request.url}`);
  const self = {
    location: new URL(ORIGIN),
    addEventListener: (type: string, handler: Handler) => (handlers[type] = handler),
    skipWaiting: vi.fn(),
    clients: { claim: vi.fn(async () => undefined) },
  };
  runInNewContext(SOURCE, { self, caches, fetch: fetchMock, URL, Set, Promise });

  async function lifecycle(type: string, data?: unknown) {
    let pending: Promise<unknown> = Promise.resolve();
    handlers[type]!({ data, waitUntil: (p: Promise<unknown>) => (pending = p) });
    await pending;
  }

  /** Dispatch a fetch; returns the response, or null when the worker left it alone. */
  async function request(path: string, init: { method?: string; mode?: string } = {}) {
    let response: Promise<unknown> | null = null;
    handlers.fetch!({
      request: { url: `${ORIGIN}${path}`, method: init.method ?? 'GET', mode: init.mode ?? 'cors' },
      respondWith: (p: Promise<unknown>) => (response = p),
    });
    return response === null ? null : await response;
  }

  return { lifecycle, request, stores, caches, fetchMock, self };
}

describe('service worker', () => {
  it('precaches only hashed assets and static files, never index.html', async () => {
    const worker = loadWorker();
    await worker.lifecycle('install');

    const cached = [...worker.stores.values()].flatMap((store) => [...store.keys()]);
    expect(cached).toContain('/assets/index-abc123.js');
    expect(cached).toContain('/offline.html');
    expect(cached).toContain('/icons/icon-192.png');
    expect(cached).not.toContain('/index.html');
    expect(cached.every((p) => p.startsWith('/assets/') || !p.startsWith('/api'))).toBe(true);
    expect(worker.self.skipWaiting).not.toHaveBeenCalled();
  });

  it('leaves every API request, OAuth callbacks included, to the network', async () => {
    const worker = loadWorker();
    await worker.lifecycle('install');

    expect(await worker.request('/api/o/demo/companies')).toBeNull();
    expect(
      await worker.request('/api/auth/microsoft/callback?code=x', { mode: 'navigate' }),
    ).toBeNull();
    expect(await worker.request('/api/o/demo/companies', { method: 'POST' })).toBeNull();
  });

  it('fetches pages from the network and shows the offline page without a connection', async () => {
    const worker = loadWorker();
    await worker.lifecycle('install');

    expect(await worker.request('/o/demo/companies', { mode: 'navigate' })).toBe(
      `network ${ORIGIN}/o/demo/companies`,
    );

    worker.fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    expect(await worker.request('/o/demo/companies/1', { mode: 'navigate' })).toBe(
      'cached /offline.html',
    );
  });

  it('serves precached assets from the cache and ignores everything else', async () => {
    const worker = loadWorker();
    await worker.lifecycle('install');

    expect(await worker.request('/assets/index-abc123.js')).toBe('cached /assets/index-abc123.js');
    expect(await worker.request('/assets/unknown.js')).toBeNull();
    expect(await worker.request('/uploads/logo.png')).toBeNull();
  });

  it('deletes every other cache on activate and when asked to clear runtime caches', async () => {
    const worker = loadWorker();
    await worker.lifecycle('install');
    worker.stores.set('crm-static-old', new Map());
    worker.stores.set('someone-else', new Map([['/api/x', 'data']]));

    await worker.lifecycle('activate');
    expect([...worker.stores.keys()]).toHaveLength(1);
    expect([...worker.stores.keys()][0]).toMatch(/^crm-static-[0-9a-f]{12}$/);

    worker.stores.set('runtime', new Map([['/api/y', 'data']]));
    await worker.lifecycle('message', { type: 'CLEAR_RUNTIME_CACHES' });
    expect([...worker.stores.keys()]).toHaveLength(1);
  });

  it('activates a waiting version only when the page asks', async () => {
    const worker = loadWorker();
    await worker.lifecycle('message', { type: 'SKIP_WAITING' });
    expect(worker.self.skipWaiting).toHaveBeenCalled();
  });
});

describe('renderServiceWorker', () => {
  const template = readFileSync(new URL('./sw.js', import.meta.url), 'utf8');

  it('versions the worker by build, so a deploy installs a new one', () => {
    const a = renderServiceWorker(template, ['/assets/index-aaa.js']);
    const b = renderServiceWorker(template, ['/assets/index-bbb.js']);
    const version = (s: string) => /const VERSION = "([0-9a-f]+)"/.exec(s)?.[1];
    expect(version(a)).toMatch(/^[0-9a-f]{12}$/);
    expect(version(a)).not.toBe(version(b));
    expect(renderServiceWorker(template, ['/assets/index-aaa.js'])).toBe(a);
  });

  it('refuses a template without its placeholders', () => {
    expect(() => renderServiceWorker('self.x = 1;', [])).toThrow(/placeholders/);
  });
});
