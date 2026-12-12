import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { DPA } from '@/legal/documents';
import { mockMatchMedia, renderApp, signedInMember } from '@/test/renderApp';

function showPrivacy() {
  signedInMember('production', {
    'GET /api/o/exempel/settings/privacy': () =>
      Response.json({
        settings: {
          default_legal_basis: 'legitimate_interest',
          lia_text: null,
          lia_updated_at: null,
          lia_updated_by: null,
          privacy_notice_url: null,
          stale_after_months: 24,
        },
      }),
    'GET /api/o/exempel/settings/privacy/dpa': () =>
      Response.json({
        dpa: {
          gdpr_role: 'customer_controller',
          current_version: DPA.version,
          accepted_version: null,
          accepted_at: null,
          accepted_by_name: null,
          signatory_title: null,
          state: 'not_accepted',
        },
      }),
  });
  renderApp('/o/exempel/settings/privacy');
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('SettingsLayout (#290)', () => {
  it('folds the sections under the current one on phones', async () => {
    mockMatchMedia(true);
    showPrivacy();
    const nav = await screen.findByRole('navigation', { name: 'Inställningar' });
    const picker = nav.querySelector('details');
    expect(picker).not.toBeNull();
    expect(picker?.open).toBe(false);
    expect(picker?.querySelector('summary')).toHaveTextContent(/^Integritet$/);
  });

  it('lists the sections openly on wider screens', async () => {
    mockMatchMedia(false);
    showPrivacy();
    const nav = await screen.findByRole('navigation', { name: 'Inställningar' });
    expect(nav.querySelector('details')).toBeNull();
    expect(screen.getByRole('link', { name: 'Integritet' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });
});
