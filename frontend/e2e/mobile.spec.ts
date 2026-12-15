/**
 * #132 on real phones' engines (iPhone 13: WebKit, Pixel 7: Chromium): the lists, a record
 * page, the kanban, Följ upp idag and Översikt fit a 360 px wide screen without sideways
 * scrolling, and axe finds nothing on them. The organization switch runs on phones too
 * (two-orgs.spec.ts).
 */
import {
  expect,
  expectNoA11yViolations,
  login,
  ORGS,
  sidewaysOverflow,
  test,
  type OrgSlug,
} from './fixtures';

const ORG: OrgSlug = ORGS.programvara;

test.beforeEach(async ({ page }) => {
  // The narrowest phones in use; the projects' own widths are 390 and 412.
  await page.setViewportSize({ width: 360, height: 780 });
  await login(page, { org: ORG, role: 'owner' });
});

async function expectFits(page: import('@playwright/test').Page): Promise<void> {
  await page.waitForLoadState('networkidle');
  expect(await sidewaysOverflow(page), `sideways scroll on ${page.url()}`).toBe(0);
  await expectNoA11yViolations(page);
}

for (const [path, heading] of [
  ['companies', 'Företag'],
  ['people', 'Kontaktpersoner'],
  ['deals', 'Affärer'],
  ['follow-ups', 'Följ upp idag'],
  ['oversikt', 'Översikt'],
  // Wide tables in their own scroll box, and the settings column no wider than the screen (#290).
  ['trash', 'Papperskorg'],
  ['settings/members', 'Medlemmar'],
  ['settings/api', 'API'],
] as const) {
  test(`${heading} fits the screen`, async ({ page }) => {
    await page.goto(`/o/${ORG}/${path}`);
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    await expectFits(page);
  });
}

test('a record page fits the screen', async ({ page }) => {
  await page.goto(`/o/${ORG}/companies`);
  // On phones the list is cards, each headed by a link to the record.
  const first = page.getByRole('main').getByRole('heading', { level: 2 }).getByRole('link');
  const name = (await first.first().textContent()) ?? '';
  await first.first().click();
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Tillbaka till Företag' })).toBeVisible();
  await expectFits(page);
});

test('the kanban scrolls inside itself, not the page', async ({ page }) => {
  await page.goto(`/o/${ORG}/deals`);
  await page
    .getByRole('group', { name: 'Visning' })
    .getByRole('button', { name: 'Kanban' })
    .click();
  await expect(
    page.getByRole('group', { name: 'Visning' }).getByRole('button', { name: 'Kanban' }),
  ).toHaveAttribute('aria-pressed', 'true');
  await expectFits(page);
});

test('the menu scrolls to its last item on a short phone', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 600 });
  await page.goto(`/o/${ORG}/oversikt`);
  await page.getByRole('button', { name: /^Öppna meny/ }).click();
  const drawer = page.getByRole('dialog', { name: 'Meny' });
  const powered = drawer.getByRole('link', { name: /Powered and developed by/ });
  await expect(powered).not.toBeInViewport();

  // The sidebar scrolls inside the drawer; the close button stays where it is.
  await powered.scrollIntoViewIfNeeded();
  await expect(powered).toBeInViewport();
  await expect(drawer.getByRole('link', { name: 'Inställningar' })).toBeInViewport();
  await expect(drawer.getByRole('button', { name: 'Stäng meny' })).toBeInViewport();
  expect(await drawer.locator('.sidebar').evaluate((sidebar) => sidebar.scrollTop)).toBeGreaterThan(
    0,
  );
});
