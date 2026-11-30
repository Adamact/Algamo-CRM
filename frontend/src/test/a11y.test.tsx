import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { expectNoA11yViolations } from '@/test/a11y';

describe('expectNoA11yViolations', () => {
  it('fails on an icon button without an accessible name', async () => {
    const { container } = render(
      <main>
        <button type="button">
          <svg aria-hidden="true" />
        </button>
      </main>,
    );

    await expect(expectNoA11yViolations(container)).rejects.toThrow(/button-name/);
  });

  it('passes on a labelled button', async () => {
    const { container } = render(
      <main>
        <button type="button" aria-label="Stäng">
          <svg aria-hidden="true" />
        </button>
      </main>,
    );

    await expect(expectNoA11yViolations(container)).resolves.toBeUndefined();
  });
});
