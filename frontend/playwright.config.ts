/**
 * End-to-end tests (#259): the built frontend against a real, seeded backend, in Chromium
 * and WebKit. How to run them: docs/testing.md#end-to-end-tests.
 *
 * Playwright starts the stack on its own ports, next to the dev servers (5173, 8020):
 * the API on E2E_API_PORT (8030) with the test login, the worker (imports run as jobs), and
 * `vite preview` of a fresh build on E2E_PORT (4173), which proxies /api to the API. They
 * use the database and Redis of the environment (.env, or DATABASE_URL and REDIS_URL),
 * which must be migrated and seeded: `uv run crm db-seed --reset`.
 */
import { defineConfig, devices } from '@playwright/test';

const PORT = Number(process.env.E2E_PORT ?? 4173);
const API_PORT = Number(process.env.E2E_API_PORT ?? 8030);
const BASE_URL = `http://localhost:${PORT}`;
const CI = Boolean(process.env.CI);

// For the API and the worker; everything else comes from .env or the environment.
const backendEnv = {
  APP_BASE_URL: BASE_URL,
  ENABLE_TEST_LOGIN: 'true',
  // The seeded mailboxes are fictional: the in-memory provider, never Microsoft Graph (R1).
  MAIL_PROVIDER_MODE: 'fake',
};

// Phones run the specs written for them and the organization switch.
const PHONE_SPECS = /(mobile|two-orgs)\.spec\.ts$/;

export default defineConfig({
  testDir: './e2e',
  forbidOnly: CI,
  retries: CI ? 1 : 0,
  workers: CI ? 2 : 1,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: CI
    ? [['github'], ['list'], ['html', { open: 'never' }]]
    : [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: BASE_URL,
    locale: 'sv-SE',
    timezoneId: 'Europe/Stockholm',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'desktop',
      use: { ...devices['Desktop Chrome'] },
      testIgnore: /mobile\.spec\.ts$/,
    },
    { name: 'iphone-13', use: { ...devices['iPhone 13'] }, testMatch: PHONE_SPECS },
    { name: 'pixel-7', use: { ...devices['Pixel 7'] }, testMatch: PHONE_SPECS },
  ],
  webServer: [
    {
      command: `uv run crm serve --host 127.0.0.1 --port ${API_PORT}`,
      cwd: '..',
      url: `http://127.0.0.1:${API_PORT}/api/health`,
      env: backendEnv,
      reuseExistingServer: !CI,
      timeout: 120_000,
    },
    {
      command: 'uv run crm worker',
      cwd: '..',
      env: backendEnv,
      wait: { stdout: /worker started/ },
      timeout: 120_000,
    },
    {
      command: 'npx vite build && npx vite preview',
      url: BASE_URL,
      env: { E2E_PORT: String(PORT), E2E_API_PORT: String(API_PORT) },
      reuseExistingServer: !CI,
      timeout: 240_000,
    },
  ],
});
