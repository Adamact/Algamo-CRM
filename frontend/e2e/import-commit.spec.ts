/**
 * #60: the import wizard from upload to Importera, against the real API and worker (the
 * analysis and the commit run as background jobs). The rows are fictional, with names
 * unique to the run, so a second run creates new companies instead of finding duplicates.
 */
import { expect, expectNoA11yViolations, login, ORGS, test } from './fixtures';

test('imports companies from a CSV file through every step of the wizard', async ({ page }) => {
  test.setTimeout(120_000);
  const run = Date.now().toString(36);
  const names = [`E2E Fjällbolaget ${run} AB`, `E2E Kustbolaget ${run} AB`];
  const csv = [
    'Namn,Webbplats,Ort',
    `${names[0]},fjall-${run}.example,Umeå`,
    `${names[1]},kust-${run}.example,Luleå`,
  ].join('\n');

  await login(page, { org: ORGS.programvara, role: 'owner' });
  await page.goto(`/o/${ORGS.programvara}/importera?shape=companies`);
  await page
    .locator('input[type=file]')
    .first()
    .setInputFiles({ name: 'kunder.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) });

  // Ladda upp: the file is read in the browser.
  const file = page.getByRole('article', { name: 'kunder.csv' });
  await expect(file.getByText('2 rader')).toBeVisible();
  await expect(file.getByRole('radio', { name: /^Företag/ })).toBeChecked();
  await expectNoA11yViolations(page);
  await page.getByRole('button', { name: 'Nästa: Mappa kolumner' }).click();

  // Mappa kolumner: Namn, Webbplats and Ort map themselves.
  const mapping = page.getByRole('region', { name: 'Mappa kolumner' });
  for (const column of ['Namn', 'Webbplats', 'Ort']) {
    await expect(mapping.getByRole('row', { name: new RegExp(`^${column} `) })).toContainText(
      'Automatiskt mappad',
    );
  }
  await expectNoA11yViolations(page);
  await page.getByRole('button', { name: 'Nästa: Granska' }).click();

  // Granska: the worker's analysis finds two new companies.
  const review = page.getByRole('region', { name: 'Granska' });
  await expect(review.getByText('2 rader · 2 OK · 0 varningar · 0 fel')).toBeVisible({
    timeout: 30_000,
  });
  await expect(review.getByText('2 nya, 0 uppdateras, 0 återställs, 0 hoppas över')).toBeVisible();
  await expectNoA11yViolations(page);
  await page.getByRole('button', { name: 'Nästa: Importera' }).click();

  // Importera: confirm, then the worker commits in the background while the page polls.
  const step = page.getByRole('region', { name: 'Importera' });
  await expect(step.getByRole('button', { name: '2 kunder skapas' })).toBeVisible();
  await step.getByRole('button', { name: 'Starta import' }).click();
  await page
    .getByRole('dialog', { name: 'Starta importen?' })
    .getByRole('button', { name: 'Starta import' })
    .click();
  await expect(step.getByRole('list', { name: 'Importen är klar' })).toContainText(
    '2 kunder skapades',
    { timeout: 60_000 },
  );
  await expectNoA11yViolations(page);

  await step.getByRole('link', { name: 'Visa importerade kunder' }).click();
  for (const name of names) {
    await expect(page.getByRole('link', { name, exact: true })).toBeVisible();
  }
});
