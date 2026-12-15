/**
 * #399: in a short desktop window (a browser snapped to half the screen) the sidebar
 * scrolls on its own to its last item, expanded and collapsed; the main area scrolls on its
 * own; the window itself never scrolls, so the shell stays in place. Below 768 px the
 * sidebar is a drawer, which scrolls the same way.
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

test.describe('a window narrower than 768 px', () => {
  test.use({ viewport: { width: 600, height: 500 } });

  test('the menu drawer scrolls to its last item, the page behind it stays', async ({ page }) => {
    await page.getByRole('button', { name: /^Öppna meny/ }).click();
    const drawer = page.getByRole('dialog', { name: 'Meny' });
    const powered = drawer.getByRole('link', { name: /Powered and developed by/ });
    await expect(powered).not.toBeInViewport();

    await wheelToEnd(page, drawer.getByRole('link', { name: 'Företag' }));

    await expect(powered).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollTop)).toBe(0);
    // The close button stays put inside the opaque organization row, so no scrolled row
    // ends up under it, where a tap would close the menu instead.
    const close = await drawer.getByRole('button', { name: 'Stäng meny' }).boundingBox();
    const orgRow = await drawer.locator('.sidebar__org').boundingBox();
    expect(close && orgRow).toBeTruthy();
    expect(close!.y).toBeGreaterThanOrEqual(orgRow!.y);
    expect(close!.y + close!.height).toBeLessThanOrEqual(orgRow!.y + orgRow!.height);
  });

  test('the Notiser panel follows the bell when the menu scrolls', async ({ page }) => {
    await page.getByRole('button', { name: /^Öppna meny/ }).click();
    const drawer = page.getByRole('dialog', { name: 'Meny' });
    await drawer.getByRole('button', { name: /^Notiser/ }).click();
    const panel = drawer.getByRole('dialog', { name: 'Notiser' });
    await expect(panel).toBeVisible();
    const before = (await panel.boundingBox())!.y;

    // The wheel over the organization row scrolls the menu; it fires no pointerdown, so
    // the panel stays open.
    await wheelToEnd(page, drawer.locator('.sidebar__org'));

    await expect(panel).toBeVisible();
    expect((await panel.boundingBox())!.y).toBeLessThan(before);
  });
});
