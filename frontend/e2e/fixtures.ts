/**
 * Shared fixtures for the end-to-end specs (#259): sign-in through the test login as a
 * seeded user, an axe check, and a guard that the browser only talks to our own origin.
 */
import AxeBuilder from '@axe-core/playwright';
import { expect, test as base, type Page } from '@playwright/test';

/** The seeded organizations and users (docs/seeding.md): fictional, fixed by the seed. */
export const ORGS = {
  programvara: 'demo-programvara',
  bygg: 'exempel-bygg',
  partner: 'demo-partner',
} as const;

export type OrgSlug = (typeof ORGS)[keyof typeof ORGS];
export type Role = 'owner' | 'admin' | 'member' | 'read_only';

const USERS: Record<OrgSlug, Partial<Record<Role, string>>> = {
  'demo-programvara': {
    owner: 'asa.ohman@demo-programvara.example',
    admin: 'jorgen.alvstrom@demo-programvara.example',
  },
  'exempel-bygg': { owner: 'marta.ekstrom@exempel-bygg.example' },
  'demo-partner': {
    owner: 'bjorn.sjostrom@demo-partner.test',
    admin: 'linnea.aberg@demo-partner.test',
    member: 'goran.hagglund@demo-partner.test',
    read_only: 'mans.lovgren@demo-partner.test',
  },
};

/** Admin in Demo Programvara and member of Demo Partnerförening: the R3 case. */
export const TWO_ORG_USER = 'jorgen.alvstrom@demo-programvara.example';

/** Signs in as the seeded user with that role through the test login (ENABLE_TEST_LOGIN). */
export async function login(
  page: Page,
  user: { org: OrgSlug; role: Role } | { email: string },
): Promise<void> {
  const email = 'email' in user ? user.email : USERS[user.org][user.role];
  if (!email) throw new Error(`no seeded ${'role' in user ? user.role : ''} user`);
  // The CSRF check (#103) wants our origin and the API client's header.
  const response = await page.request.post('/api/test/login', {
    data: { email },
    headers: { Origin: new URL(baseUrl()).origin, 'X-CRM-Request': '1' },
  });
  expect(response.status(), await response.text()).toBe(204);
}

function baseUrl(): string {
  return test.info().project.use.baseURL ?? 'http://localhost:4173';
}

/** Fails on any axe violation of impact serious or critical, as src/test/a11y.ts does. */
export async function expectNoA11yViolations(page: Page): Promise<void> {
  // Label in Name (WCAG 2.5.3) is off by default as "experimental"; an aria-label that hid
  // the Översikt funnel's rates got through without it (#291).
  const results = await new AxeBuilder({ page })
    .options({ rules: { 'label-content-name-mismatch': { enabled: true } } })
    .analyze();
  const blocking = results.violations.filter(
    (violation) => violation.impact === 'serious' || violation.impact === 'critical',
  );
  const report = blocking.map(
    (violation) =>
      `${violation.id} (${violation.impact}): ${violation.help}\n` +
      violation.nodes.map((node) => `  ${node.target.join(' ')}: ${node.html}`).join('\n'),
  );
  expect(report, `Accessibility violations on ${page.url()}`).toEqual([]);
}

/**
 * How far the page is wider than the viewport, in CSS pixels (0: no sideways scroll).
 * Compared with the configured width: phone emulation widens window.innerWidth to the
 * content, so `scrollWidth <= innerWidth` alone would always hold.
 */
export async function sidewaysOverflow(page: Page): Promise<number> {
  const width = page.viewportSize()?.width ?? 0;
  const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
  return Math.max(scrollWidth - width, 0);
}

export const test = base.extend<{ ownOriginOnly: void }>({
  // R1 and R2 in the browser: every request goes to our own origin, so nothing reaches
  // Microsoft Graph or any other service. Checked after each test.
  ownOriginOnly: [
    async ({ context }, use) => {
      const elsewhere: string[] = [];
      const ours = new URL(baseUrl()).host;
      context.on('request', (request) => {
        const url = new URL(request.url());
        if (url.protocol.startsWith('http') && url.host !== ours) elsewhere.push(url.origin);
      });
      await use();
      expect([...new Set(elsewhere)], 'requests to other origins').toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
