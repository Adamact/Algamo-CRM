/**
 * Writes dist/sw.js from sw/sw.js at build time (#133): the build's hashed assets plus
 * the static files below become the precache list, and a hash of that list and of the
 * worker's own source becomes its version, so each deploy installs a new worker.
 * No PWA framework plugin: the worker stays small enough to read.
 */
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

import type { Plugin } from 'vite';

/** Static, non-sensitive files from public/ that the worker precaches. */
export const STATIC_FILES = [
  '/offline.html',
  '/offline.css',
  '/favicon.png',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/icon-maskable-512.png',
];

const VERSION_TOKEN = "'__CRM_SW_VERSION__'";
const PRECACHE_TOKEN = '/* __CRM_SW_PRECACHE__ */ []';

/** The worker's source with its version and precache list filled in. */
export function renderServiceWorker(template: string, assets: string[]): string {
  if (!template.includes(VERSION_TOKEN) || !template.includes(PRECACHE_TOKEN)) {
    throw new Error('sw/sw.js lost its build placeholders');
  }
  const precache = [
    ...assets.filter((path) => path.startsWith('/assets/')).sort(),
    ...STATIC_FILES,
  ];
  const version = createHash('sha256')
    .update(template)
    .update(precache.join('\n'))
    .digest('hex')
    .slice(0, 12);
  return template
    .replace(VERSION_TOKEN, JSON.stringify(version))
    .replace(PRECACHE_TOKEN, JSON.stringify(precache));
}

export function serviceWorker(templatePath: string): Plugin {
  return {
    name: 'crm-service-worker',
    apply: 'build',
    generateBundle(_options, bundle) {
      const assets = Object.keys(bundle)
        .filter((file) => !file.endsWith('.map'))
        .map((file) => `/${file}`);
      this.emitFile({
        type: 'asset',
        fileName: 'sw.js',
        source: renderServiceWorker(readFileSync(templatePath, 'utf8'), assets),
      });
    },
  };
}
