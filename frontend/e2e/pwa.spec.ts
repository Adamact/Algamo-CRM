/**
 * #133 in Chromium: the manifest has no errors, a page opened offline shows the offline
 * page, and Cache Storage holds only the static cache, never customer data (R2).
 */
import { expect, login, ORGS, test } from './fixtures';

test.skip(({ browserName }) => browserName !== 'chromium', 'reads the manifest through CDP');

test('the manifest has no errors', async ({ page }) => {
  await page.goto('/login');
  const cdp = await page.context().newCDPSession(page);
  const manifest = await cdp.send('Page.getAppManifest');
  expect(manifest.url).toMatch(/\/manifest\.webmanifest$/);
  expect(manifest.errors).toEqual([]);
});

test('offline, a page shows the offline page and only static files are cached', async ({
  page,
  context,
}) => {
  await login(page, { org: ORGS.programvara, role: 'owner' });
  await page.goto(`/o/${ORGS.programvara}/companies`);
  await expect(page.getByRole('heading', { level: 1, name: 'Företag' })).toBeVisible();
  // The worker installs on the first visit and controls the pages after a reload.
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));
  if (!(await page.evaluate(() => navigator.serviceWorker.controller !== null))) {
    await page.reload();
  }
  await page.waitForFunction(() => navigator.serviceWorker.controller !== null);

  await context.setOffline(true);
  try {
    await page.goto(`/o/${ORGS.programvara}/people`);
    await expect(page.getByRole('heading', { level: 1, name: 'Du är offline' })).toBeVisible();
    await expect(page).toHaveTitle('Offline – Älgamo CRM');
  } finally {
    await context.setOffline(false);
  }

  const cached = await page.evaluate(async () => {
    const names = await caches.keys();
    const urls: string[] = [];
    for (const name of names) {
      const cache = await caches.open(name);
      urls.push(...(await cache.keys()).map((request) => new URL(request.url).pathname));
    }
    return { names, urls };
  });
  expect(cached.names.length).toBeGreaterThan(0);
  for (const name of cached.names) expect(name).toMatch(/^crm-static-/);
  expect(cached.urls).toContain('/offline.html');
  expect(cached.urls.filter((url) => url.startsWith('/api/'))).toEqual([]);
});
