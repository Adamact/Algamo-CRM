// Fails the build check if dist/index.html contains an inline <script> (no src) or an
// inline event handler attribute (onclick=, onload=, ...). The production CSP (#103) has
// script-src 'self' without 'unsafe-inline', so such code would be blocked anyway: this
// catches it at build time instead of in the browser.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const file = fileURLToPath(new URL('../dist/index.html', import.meta.url));
const html = readFileSync(file, 'utf-8');
const problems = [];

for (const match of html.matchAll(/<script\b([^>]*)>/gi)) {
  if (!/\bsrc\s*=/i.test(match[1])) problems.push(`inline <script${match[1]}>`);
}
for (const match of html.matchAll(/<[a-z][^>]*\s(on[a-z]+)\s*=/gi)) {
  problems.push(`inline event handler ${match[1]}=`);
}

if (problems.length > 0) {
  console.error(`check-no-inline-scripts: ${file}\n  ${problems.join('\n  ')}`);
  process.exit(1);
}
console.log('check-no-inline-scripts: ok');
