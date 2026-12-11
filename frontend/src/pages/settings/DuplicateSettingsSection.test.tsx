import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { expectNoA11yViolations } from '@/test/a11y';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

import { bareDomain } from './DuplicateSettingsSection';

const SECTION = '/api/o/exempel/settings/sections/dedupe';

afterEach(() => {
  vi.unstubAllGlobals();
});

function bodyOf(mock: ReturnType<typeof vi.fn>, call = 0): unknown {
  const [init] = mock.mock.calls[call] as unknown as [RequestInit];
  return JSON.parse(String(init.body));
}

describe('Inställningar → Dubbletter (#59)', () => {
  it('adds a domain as the server stores it and removes one', async () => {
    let saved = ['stud.exempel.example'];
    const patch = vi.fn((init: RequestInit | undefined) => {
      saved = (JSON.parse(String(init?.body)) as { ignored_domains: string[] }).ignored_domains;
      return Response.json({ ignored_domains: saved });
    });
    signedInMember('production', {
      [`GET ${SECTION}`]: () => Response.json({ ignored_domains: saved }),
      [`PATCH ${SECTION}`]: patch,
    });
    const { container } = renderApp('/o/exempel/settings/duplicates');

    const list = await screen.findByRole('list', {
      name: 'Domäner som aldrig kopplar ihop företag',
    });
    expect(within(list).getByText('stud.exempel.example')).toBeTruthy();
    await expectNoA11yViolations(container);

    fireEvent.change(screen.getByLabelText('Domän'), {
      target: { value: 'https://www.Personal.Exempel.example/om' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Lägg till' }));
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(bodyOf(patch)).toEqual({
      ignored_domains: ['stud.exempel.example', 'personal.exempel.example'],
    });
    expect(await screen.findByText('personal.exempel.example')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Ta bort stud.exempel.example' }));
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
    expect(bodyOf(patch, 1)).toEqual({ ignored_domains: ['personal.exempel.example'] });
  });

  it('refuses what is not a domain, or one already listed', async () => {
    const patch = vi.fn(() => Response.json({}));
    signedInMember('production', {
      [`GET ${SECTION}`]: () => Response.json({ ignored_domains: ['stud.exempel.example'] }),
      [`PATCH ${SECTION}`]: patch,
    });
    renderApp('/o/exempel/settings/duplicates');
    const input = await screen.findByLabelText('Domän');

    fireEvent.change(input, { target: { value: 'inte en domän' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lägg till' }));
    expect(
      await screen.findByText('Ange en domän, till exempel student.exempel.example.'),
    ).toBeTruthy();
    fireEvent.change(input, { target: { value: 'STUD.exempel.example' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lägg till' }));
    expect(await screen.findByText('Domänen finns redan i listan.')).toBeTruthy();
    expect(patch).not.toHaveBeenCalled();
  });

  it('only shows the list to a member who cannot edit settings', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
        }),
      [`GET ${SECTION}`]: () => Response.json({ ignored_domains: ['stud.exempel.example'] }),
    });
    renderApp('/o/exempel/settings/duplicates');
    expect(await screen.findByText('Bara administratörer kan ändra listan.')).toBeTruthy();
    expect(screen.queryByLabelText('Domän')).toBeNull();
    expect(screen.queryByRole('button', { name: /Ta bort/ })).toBeNull();
  });
});

describe('bareDomain', () => {
  it.each([
    ['https://www.Student.Exempel.example/om-oss?x=1', 'student.exempel.example'],
    ['stud.exempel.example.', 'stud.exempel.example'],
    ['  EXEMPEL.example ', 'exempel.example'],
  ])('%s → %s', (input, expected) => {
    expect(bareDomain(input)).toBe(expected);
  });
});
