import { fileURLToPath, URL } from 'node:url';

import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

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
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    // Date tests assume Swedish local time, including DST changes.
    env: { TZ: 'Europe/Stockholm' },
  },
});
