import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { App } from '@/App';

describe('App', () => {
  it('renders the product name', async () => {
    render(<App />);

    expect(await screen.findByRole('heading', { name: 'Älgamo CRM' })).toBeInTheDocument();
  });
});
