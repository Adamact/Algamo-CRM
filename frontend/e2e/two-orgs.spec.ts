/**
 * R3 in the browser (#259): Jörgen Älvström belongs to two seeded organizations. After he
 * switches organization, the lists show only the active organization's records. Names
 * repeat between the seeded organizations, so records are compared by id.
 */
import type { Page } from '@playwright/test';

import { expect, expectNoA11yViolations, login, ORGS, test, TWO_ORG_USER } from './fixtures';

/** The sidebar sits behind "Meny" on phones; a navigation closes it. */
async function openNavigation(page: Page): Promise<void> {
  const menu = page.getByRole('button', { name: 'Öppna meny' });
  if (!(await menu.isVisible())) return;
  const dialog = page.getByRole('dialog', { name: 'Meny' });
  await expect(dialog).toBeHidden();
  await menu.click();
  await expect(dialog).toBeVisible();
}

/** Ids of the records of one type linked from the list, all in that organization. */
async function listedIds(page: Page, org: string, type: string): Promise<Set<string>> {
  const main = page.getByRole('main');
  const links = main.locator(`a[href^="/o/${org}/${type}/"]`);
  await expect(links.first()).toBeVisible();
  // Nothing on the page links into another organization.
  await expect(main.locator(`a[href^="/o/"]:not([href^="/o/${org}/"])`)).toHaveCount(0);
  const hrefs = await links.evaluateAll((anchors) =>
    anchors.map((anchor) => anchor.getAttribute('href') ?? ''),
  );
  return new Set(hrefs.map((href) => href.split('/')[4] ?? ''));
}

test('switching organization shows only the active organization’s records', async ({ page }) => {
  await login(page, { email: TWO_ORG_USER });
  await page.goto(`/o/${ORGS.programvara}/companies`);
  const companies = await listedIds(page, ORGS.programvara, 'companies');
  await page.goto(`/o/${ORGS.programvara}/people`);
  const people = await listedIds(page, ORGS.programvara, 'people');

  // The switch keeps the section: Kontaktpersoner, now Demo Partnerförening's.
  await openNavigation(page);
  await page.getByRole('button', { name: 'Byt organisation: Demo Programvara AB' }).click();
  await page.getByRole('menuitem', { name: /^Demo Partnerförening/ }).click();
  await expect(page).toHaveURL(new RegExp(`/o/${ORGS.partner}/people$`));
  await expect(page.getByRole('heading', { level: 1, name: 'Kontaktpersoner' })).toBeVisible();
  const partnerPeople = await listedIds(page, ORGS.partner, 'people');
  expect([...partnerPeople].filter((id) => people.has(id))).toEqual([]);

  await openNavigation(page);
  await page
    .getByRole('navigation', { name: 'Huvudmeny' })
    .getByRole('link', { name: 'Företag' })
    .click();
  await expect(page).toHaveURL(new RegExp(`/o/${ORGS.partner}/companies$`));
  const partnerCompanies = await listedIds(page, ORGS.partner, 'companies');
  expect([...partnerCompanies].filter((id) => companies.has(id))).toEqual([]);
  await expectNoA11yViolations(page);
});
