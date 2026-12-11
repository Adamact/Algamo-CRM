import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearRuntimeCaches, noteOrganization, resetServiceWorkerState } from '@/lib/serviceWorker';

describe('runtime cache cleanup (#133)', () => {
  let names: string[];
  const postMessage = vi.fn();

  beforeEach(() => {
    resetServiceWorkerState();
    names = ['crm-static-abc123', 'runtime-data', 'other'];
    vi.stubGlobal('caches', {
      keys: vi.fn(async () => [...names]),
      delete: vi.fn(async (name: string) => {
        names = names.filter((n) => n !== name);
        return true;
      }),
    });
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: { controller: { postMessage } },
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    postMessage.mockReset();
    Reflect.deleteProperty(navigator, 'serviceWorker');
  });

  it('keeps only the static cache and tells the worker', async () => {
    await clearRuntimeCaches();
    expect(names).toEqual(['crm-static-abc123']);
    expect(postMessage).toHaveBeenCalledWith({ type: 'CLEAR_RUNTIME_CACHES' });
  });

  it('clears when switching organization, not on the first one or a reload of the same', async () => {
    await noteOrganization('org-a');
    await noteOrganization('org-a');
    expect(names).toHaveLength(3);

    await noteOrganization('org-b');
    expect(names).toEqual(['crm-static-abc123']);
  });
});
