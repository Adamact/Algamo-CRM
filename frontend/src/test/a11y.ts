import axe from 'axe-core';

/**
 * Runs axe-core on a rendered container and fails on serious or critical violations.
 * Later pages reuse it: `await expectNoA11yViolations(container)`.
 *
 * jsdom has no layout, so rules that need real rendering (colour contrast) are off;
 * contrast is covered by the design tokens.
 */
export async function expectNoA11yViolations(container: Element): Promise<void> {
  const results = await axe.run(container, {
    resultTypes: ['violations'],
    rules: { 'color-contrast': { enabled: false } },
  });
  const blocking = results.violations.filter(
    (violation) => violation.impact === 'serious' || violation.impact === 'critical',
  );
  if (blocking.length > 0) {
    const report = blocking
      .map(
        (violation) =>
          `${violation.id} (${violation.impact}): ${violation.help}\n` +
          violation.nodes.map((node) => `  ${node.html}`).join('\n'),
      )
      .join('\n');
    throw new Error(`Accessibility violations:\n${report}`);
  }
}
