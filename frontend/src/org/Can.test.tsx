import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it } from 'vitest';

import { Can } from '@/org/Can';
import { roleDescription, roleLabel, ROLES } from '@/org/roles';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { TEST_ORG } from '@/test/renderApp';

function withPermissions(permissions: string[], children: ReactNode) {
  const value: OrgContextValue = { ...TEST_ORG, permissions };
  return render(<OrgReactContext.Provider value={value}>{children}</OrgReactContext.Provider>);
}

const MEMBER = ['records.read', 'records.write', 'records.delete', 'members.read'];
const READER = ['records.read', 'members.read'];

describe('<Can>', () => {
  it('shows controls the member may use', () => {
    withPermissions(
      MEMBER,
      <Can permission="records.write">
        <button type="button">Spara</button>
      </Can>,
    );

    expect(screen.getByRole('button', { name: 'Spara' })).toBeEnabled();
  });

  it('hides controls without the permission', () => {
    withPermissions(
      MEMBER,
      <Can permission="members.invite">
        <button type="button">Bjud in</button>
      </Can>,
    );

    expect(screen.queryByRole('button', { name: 'Bjud in' })).not.toBeInTheDocument();
  });

  it('disables edit controls for a Läsare with the read-only tooltip', () => {
    withPermissions(
      READER,
      <Can permission="records.write" mode="disable">
        <button type="button">Spara</button>
      </Can>,
    );

    const button = screen.getByRole('button', { name: 'Spara' });
    expect(button).toBeDisabled();
    expect(button.closest('[title]')).toHaveAttribute('title', 'Du har bara läsbehörighet');
  });

  it('explains a missing permission to members who can otherwise write', () => {
    withPermissions(
      MEMBER,
      <Can permission="members.manage" mode="disable">
        <button type="button">Ändra roll</button>
      </Can>,
    );

    expect(screen.getByRole('button', { name: 'Ändra roll' })).toBeDisabled();
    expect(screen.getByTitle('Du saknar behörighet för detta.')).toBeInTheDocument();
  });
});

describe('roles', () => {
  it('has a Swedish label and description for every role', () => {
    expect(ROLES.map(roleLabel)).toEqual(['Ägare', 'Administratör', 'Medlem', 'Läsare']);
    for (const role of ROLES) {
      expect(roleDescription(role)).not.toMatch(/^tenancy\./);
    }
  });
});
