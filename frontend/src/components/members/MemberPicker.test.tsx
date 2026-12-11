import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { MemberPicker, searchKey } from '@/components/members/MemberPicker';
import { OwnerCell, type OwnerInfo } from '@/components/members/OwnerCell';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { mockApi, TEST_ORG, testSession } from '@/test/renderApp';

const MEMBERS = [
  { id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com', initials: 'AB' },
  { id: 'u2', name: 'Åsa Öberg', email: 'asa.oberg@example.com', initials: 'ÅÖ' },
  { id: 'u3', name: 'Erik Lund', email: 'erik.lund@example.com', initials: 'EL' },
];

const ANNA: OwnerInfo = { id: 'u1', name: 'Anna Berg', active: true, readOnly: false };

function renderPicker(permissions: string[], value: OwnerInfo | null, onChange = vi.fn()) {
  mockApi({
    'GET /api/auth/session': () => Response.json(testSession()),
    'GET /api/o/exempel/members/assignable': () => Response.json({ members: MEMBERS }),
  });
  const org: OrgContextValue = { ...TEST_ORG, permissions };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <OrgReactContext.Provider value={org}>
        <MemberPicker value={value} onChange={onChange} />
      </OrgReactContext.Provider>
    </QueryClientProvider>,
  );
  return onChange;
}

function options() {
  return within(screen.getByRole('listbox')).getAllByRole('option');
}

describe('searchKey', () => {
  it('ignores case and diacritics', () => {
    expect(searchKey('Åsa Öberg')).toBe('asa oberg');
    expect(searchKey('ÄLGAMO')).toBe('algamo');
  });
});

describe('<MemberPicker>', () => {
  it('lists assignable members with the Jag and Ingen shortcuts', async () => {
    renderPicker(['records.read', 'records.write'], ANNA);

    fireEvent.click(screen.getByRole('button', { name: /^Ändra Ansvarig:/ }));

    await screen.findByText('Erik Lund');
    expect(options().map((option) => option.textContent)).toEqual([
      'Jag',
      'Ingen',
      'ABAnna Berganna.berg@example.com',
      'ÅÖÅsa Öbergasa.oberg@example.com',
      'ELErik Lunderik.lund@example.com',
    ]);
  });

  it('finds Åsa when searching "asa" and picks with the keyboard', async () => {
    const onChange = renderPicker(['records.read', 'records.write'], ANNA);
    fireEvent.click(screen.getByRole('button', { name: /^Ändra Ansvarig:/ }));
    await screen.findByText('Erik Lund');

    const input = screen.getByRole('combobox', { name: 'Ansvarig' });
    fireEvent.change(input, { target: { value: 'asa' } });

    expect(options()).toHaveLength(1);
    expect(options()[0]).toHaveTextContent('Åsa Öberg');
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onChange).toHaveBeenCalledWith('u2');
  });

  it('clears the owner with Ingen', async () => {
    const onChange = renderPicker(['records.read', 'records.write'], ANNA);
    fireEvent.click(screen.getByRole('button', { name: /^Ändra Ansvarig:/ }));
    await screen.findByText('Erik Lund');

    fireEvent.click(screen.getByRole('option', { name: 'Ingen' }));

    expect(onChange).toHaveBeenCalledWith(null);
  });

  it('shows a Läsare the owner without a way to change it', () => {
    renderPicker(['records.read'], ANNA);

    expect(screen.getByText('Anna Berg')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});

describe('<OwnerCell>', () => {
  it('marks a deactivated owner and a Läsare owner with a hand-over warning', () => {
    render(
      <>
        <OwnerCell owner={{ ...ANNA, active: false }} />
        <OwnerCell owner={{ id: 'u3', name: 'Erik Lund', active: true, readOnly: true }} />
        <OwnerCell owner={null} />
      </>,
    );

    expect(screen.getByText('Anna Berg (inaktiv)')).toBeInTheDocument();
    expect(screen.getByText('Erik Lund (Läsare)')).toBeInTheDocument();
    expect(
      screen.getAllByText('Personen kan inte längre arbeta med posten – överlämna ansvaret'),
    ).toHaveLength(2);
    expect(screen.getByText('Ingen')).toBeInTheDocument();
  });
});
