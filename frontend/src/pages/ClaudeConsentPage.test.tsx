import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ConsentDetails } from '@/api/claudeConnector';
import { renderApp, signedInMember } from '@/test/renderApp';

// Built at runtime so no token-shaped literal sits in the repository.
const REQUEST = ['mcpreq', 'r'.repeat(43)].join('_');
const PAGE = `/connect/claude?request=${REQUEST}`;
const CALLBACK = 'https://claude.ai/api/mcp/auth_callback?code=c&state=s';

const DETAILS: ConsentDetails = {
  client_name: 'Claude',
  redirect_host: 'claude.ai',
  scopes: ['crm.read'],
  expires_at: '2026-12-14T08:10:00+00:00',
  organizations: [
    { id: 'o1', slug: 'exempel', name: 'Exempel Förening', enabled: true },
    { id: 'o2', slug: 'annan', name: 'Annan Förening', enabled: false },
  ],
};

function body(call: unknown): unknown {
  const [init] = call as [RequestInit];
  return JSON.parse(String(init.body));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ClaudeConsentPage (#391)', () => {
  it('lets the member pick an organization where Claude is on and allow', async () => {
    const assign = vi.fn();
    const consent = vi.fn(() => Response.json(DETAILS));
    const approve = vi.fn(() => Response.json({ redirect_url: CALLBACK }));
    signedInMember('production', {
      'POST /api/claude-connector/consent': consent,
      'POST /api/claude-connector/consent/approve': approve,
    });
    renderApp(PAGE);
    vi.stubGlobal('location', { ...window.location, assign });

    expect(
      await screen.findByRole('heading', { name: 'Anslut Claude till Älgamo CRM' }),
    ).toBeInTheDocument();
    expect(body(consent.mock.calls[0])).toEqual({ request: REQUEST });
    expect(screen.getByText(/kan inte ändra något och läser aldrig e-post/)).toBeInTheDocument();
    expect(screen.getByText('Efteråt skickas du tillbaka till claude.ai.')).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Exempel Förening' })).toBeChecked();
    expect(screen.getByRole('radio', { name: /Annan Förening/ })).toBeDisabled();
    expect(screen.getByText('(inte påslaget)')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Tillåt' }));
    expect(await screen.findByText('Skickar dig tillbaka till Claude …')).toBeInTheDocument();
    expect(body(approve.mock.calls[0])).toEqual({ request: REQUEST, organization_id: 'o1' });
    expect(assign).toHaveBeenCalledWith(CALLBACK);
  });

  it('sends Claude a refusal on Avbryt', async () => {
    const assign = vi.fn();
    const deny = vi.fn(() =>
      Response.json({
        redirect_url: 'https://claude.ai/api/mcp/auth_callback?error=access_denied',
      }),
    );
    signedInMember('production', {
      'POST /api/claude-connector/consent': () => Response.json(DETAILS),
      'POST /api/claude-connector/consent/deny': deny,
    });
    renderApp(PAGE);
    vi.stubGlobal('location', { ...window.location, assign });

    fireEvent.click(await screen.findByRole('button', { name: 'Avbryt' }));
    expect(await screen.findByText(/Skickar dig tillbaka/)).toBeInTheDocument();
    expect(body(deny.mock.calls[0])).toEqual({ request: REQUEST });
    expect(assign).toHaveBeenCalledWith(
      'https://claude.ai/api/mcp/auth_callback?error=access_denied',
    );
  });

  it('cannot allow when Claude is on in none of the member’s organizations', async () => {
    signedInMember('production', {
      'POST /api/claude-connector/consent': () =>
        Response.json({ ...DETAILS, organizations: [DETAILS.organizations[1]] }),
    });
    renderApp(PAGE);

    expect(
      await screen.findByText(/Claude är inte påslaget i någon av dina organisationer/),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tillåt' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Avbryt' })).toBeEnabled();
  });

  it('says the link is gone when the request has expired or been used', async () => {
    signedInMember('production', {
      'POST /api/claude-connector/consent': () =>
        Response.json(
          { error: { code: 'claude_request_not_found', request_id: 'r' } },
          { status: 404 },
        ),
    });
    renderApp(PAGE);

    expect(
      await screen.findByText('Länken har gått ut eller använts redan. Börja om från Claude.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tillåt' })).not.toBeInTheDocument();
  });

  it('never calls the API with a malformed request token', async () => {
    const consent = vi.fn(() => Response.json(DETAILS));
    signedInMember('production', { 'POST /api/claude-connector/consent': consent });
    renderApp('/connect/claude?request=nope');

    expect(
      await screen.findByText('Länken har gått ut eller använts redan. Börja om från Claude.'),
    ).toBeInTheDocument();
    expect(consent).not.toHaveBeenCalled();
  });
});
