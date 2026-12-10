import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createQueryClient } from '@/lib/queryClient';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { mockApi, TEST_ORG } from '@/test/renderApp';

import { type AssignableMember, assignableMembersKey, useAssignableMembers } from './members';

const MEMBERS: AssignableMember[] = [
  { id: 'm1', name: 'Anna Berg', email: 'anna.berg@example.com', initials: 'AB' },
  { id: 'm2', name: 'Erik Lund', email: 'erik.lund@example.com', initials: 'EL' },
];

/** Like the Ansvarig picker: lists the names. */
function Picker() {
  const members = useAssignableMembers();
  return (
    <ul aria-label="Väljare">
      {(members.data ?? []).map((member) => (
        <li key={member.id}>{member.name}</li>
      ))}
    </ul>
  );
}

/** Like Följ upp idag's owner filter: looks a member up by id. */
function Lookup({ id }: { id: string }) {
  const members = useAssignableMembers();
  const name = members.data?.find((member) => member.id === id)?.name;
  return <p>{name ? `Ansvarig: ${name}` : 'Ingen'}</p>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('useAssignableMembers (#236)', () => {
  it('shares one cache entry, in the server shape, between different consumers', async () => {
    const fetchMock = mockApi({
      'GET /api/o/exempel/members/assignable': () => Response.json({ members: MEMBERS }),
    });
    const client = createQueryClient();
    render(
      <QueryClientProvider client={client}>
        <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
          <Lookup id="m2" />
          <Picker />
        </OrgReactContext.Provider>
      </QueryClientProvider>,
    );

    expect(await screen.findByText('Ansvarig: Erik Lund')).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Väljare' })).toHaveTextContent('Anna BergErik Lund');
    expect(client.getQueryData(assignableMembersKey('exempel'))).toEqual({ members: MEMBERS });
    const calls = fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/assignable'));
    expect(calls).toHaveLength(1);
  });

  it('reads a cache another component filled first', async () => {
    mockApi({});
    const client = createQueryClient();
    client.setQueryData(assignableMembersKey('exempel'), { members: MEMBERS });
    render(
      <QueryClientProvider client={client}>
        <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
          <Lookup id="m1" />
        </OrgReactContext.Provider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText('Ansvarig: Anna Berg')).toBeInTheDocument();
  });

  it('is the only place the query key is written out', () => {
    const root = join(__dirname, '..');
    const offenders: string[] = [];
    const walk = (dir: string) => {
      for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const path = join(dir, entry.name);
        if (entry.isDirectory()) walk(path);
        else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)) {
          if (/'members',\s*'assignable'/.test(readFileSync(path, 'utf-8'))) {
            offenders.push(relative(root, path).replaceAll('\\', '/'));
          }
        }
      }
    };
    walk(root);
    expect(offenders).toEqual(['api/members.ts']);
  });
});
