import { fileURLToPath, URL } from 'node:url';

import react from '@vitejs/plugin-react';
import { configDefaults, defineConfig } from 'vitest/config';

import { serviceWorker } from './sw/build.ts';

export default defineConfig({
  // dist/sw.js is generated from sw/sw.js (#133).
  plugins: [react(), serviceWorker(fileURLToPath(new URL('./sw/sw.js', import.meta.url)))],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: 'localhost',
    port: 5173,
    strictPort: true,
    // The browser talks to one origin, as in production behind nginx.
    proxy: {
      '/api': { target: 'http://127.0.0.1:8020', changeOrigin: false },
      // The Claude connector's OAuth metadata (#391), as nginx forwards it.
      '/.well-known/oauth-': { target: 'http://127.0.0.1:8020', changeOrigin: false },
    },
  },
  // `vite preview` serves the production build for the end-to-end tests (#259, e2e/), with
  // the API they start on its own port; see playwright.config.ts.
  preview: {
    host: 'localhost',
    port: Number(process.env.E2E_PORT ?? 4173),
    strictPort: true,
    proxy: {
      '/api': {
        target: `http://127.0.0.1:${process.env.E2E_API_PORT ?? 8030}`,
        changeOrigin: false,
      },
      '/.well-known/oauth-': {
        target: `http://127.0.0.1:${process.env.E2E_API_PORT ?? 8030}`,
        changeOrigin: false,
      },
    },
  },
  test: {
    environment: 'jsdom',
    // Playwright's specs run in real browsers: `npm run e2e`.
    exclude: [...configDefaults.exclude, 'e2e/**'],
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    // Date tests assume Swedish local time, including DST changes.
    env: { TZ: 'Europe/Stockholm' },
  },
});
