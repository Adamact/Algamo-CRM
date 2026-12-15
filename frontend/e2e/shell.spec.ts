/**
 * #399: in a short desktop window (a browser snapped to half the screen) the sidebar
 * scrolls on its own to its last item, expanded and collapsed; the main area scrolls on its
 * own; the window itself never scrolls, so the shell stays in place.
 */
import type { Locator, Page } from '@playwright/test';

import { expect, login, ORGS, test } from './fixtures';

const ORG = ORGS.programvara;

test.use({ viewport: { width: 960, height: 500 } });

test.beforeEach(async ({ page }) => {
  await login(page, { org: ORG, role: 'owner' });
  await page.goto(`/o/${ORG}/oversikt`);
  await expect(page.getByRole('heading', { level: 1, name: 'Översikt' })).toBeVisible();
  await page.waitForLoadState('networkidle');
});

/** Turns the mouse wheel over the element until it has scrolled to its end. */
async function wheelToEnd(page: Page, over: Locator): Promise<void> {
  const box = await over.boundingBox();
  if (!box) throw new Error('nothing to scroll over');
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  for (let i = 0; i < 15; i += 1) await page.mouse.wheel(0, 120);
}

async function windowScroll(page: Page): Promise<{ top: number; overflow: number }> {
  return page.evaluate(() => ({
    top: document.documentElement.scrollTop,
    overflow: document.documentElement.scrollHeight - window.innerHeight,
  }));
}

for (const collapsed of [false, true]) {
  test(`the ${collapsed ? 'collapsed' : 'expanded'} sidebar scrolls to its last item`, async ({
    page,
  }) => {
    if (collapsed) await page.getByRole('button', { name: 'Fäll ihop sidofältet' }).click();
    const sidebar = page.locator('.sidebar');
    const powered = page.getByRole('link', { name: /Powered and developed by/ });

    // The window is too short for the whole sidebar: its footer starts out of view.
    await expect(powered).not.toBeInViewport();

    await wheelToEnd(page, sidebar.getByRole('link', { name: 'Företag' }));

    await expect(powered).toBeInViewport();
    await expect(page.getByRole('link', { name: 'Inställningar' })).toBeInViewport();
    // Neither the window nor the main area moved with it.
    expect(await windowScroll(page)).toEqual({ top: 0, overflow: 0 });
    expect(await page.locator('#main').evaluate((main) => main.scrollTop)).toBe(0);
  });
}

test('the main area scrolls on its own, the sidebar stays', async ({ page }) => {
  await wheelToEnd(page, page.getByRole('heading', { level: 1, name: 'Översikt' }));

  expect(await page.locator('#main').evaluate((main) => main.scrollTop)).toBeGreaterThan(0);
  expect(await page.locator('.sidebar').evaluate((sidebar) => sidebar.scrollTop)).toBe(0);
  expect(await windowScroll(page)).toEqual({ top: 0, overflow: 0 });
});

test('the user menu opens beside the collapsed rail, not clipped by it', async ({ page }) => {
  await page.getByRole('button', { name: 'Fäll ihop sidofältet' }).click();
  const trigger = page.getByRole('button', { name: /^Användarmeny för / });
  await wheelToEnd(page, page.locator('.sidebar'));
  await trigger.click();

  // A trial click fails when another element would take it: the rail's clipping did.
  await page.getByRole('button', { name: 'Logga ut' }).click({ trial: true });
});
