import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';

import { AmountInput, parseAmountInput } from './AmountInput';

describe('parseAmountInput', () => {
  it.each([
    ['12 500', 1_250_000],
    ['12 500,50', 1_250_050],
    ['12500', 1_250_000],
    ['12500,5', 1_250_050],
    ['12 500,50', 1_250_050],
    ['12 500 kr', 1_250_000],
    ['0', 0],
  ])('%j is %d öre', (text, minor) => {
    expect(parseAmountInput(text)).toEqual({ ok: true, minor });
  });

  it('reads an empty field as no amount', () => {
    expect(parseAmountInput('')).toEqual({ ok: true, minor: null });
    expect(parseAmountInput('   ')).toEqual({ ok: true, minor: null });
  });

  it.each(['-12 500', '−12 500', '-1'])('refuses the negative %j', (text) => {
    expect(parseAmountInput(text)).toEqual({ ok: false, reason: 'negative' });
  });

  it.each(['abc', '12,500,50', '12.500.50', '1,234', '12 500,505', '1e5', '10000000000000001'])(
    'refuses %j',
    (text) => {
      expect(parseAmountInput(text)).toEqual({ ok: false, reason: 'invalid' });
    },
  );
});

function Harness({ initial = '' }: { initial?: string }) {
  const [value, setValue] = useState(initial);
  return (
    <>
      <label htmlFor="amount">Belopp</label>
      <AmountInput id="amount" value={value} onChange={setValue} />
    </>
  );
}

describe('AmountInput', () => {
  it('writes a valid amount back in the Swedish format on blur', () => {
    render(<Harness />);
    const input = screen.getByLabelText('Belopp');
    fireEvent.change(input, { target: { value: '12500,5' } });
    fireEvent.blur(input);
    expect(input).toHaveValue('12 500,50');
    expect(input).not.toHaveAttribute('aria-invalid');
  });

  it('says in Swedish why an amount is refused', () => {
    render(<Harness />);
    const input = screen.getByLabelText('Belopp');
    fireEvent.change(input, { target: { value: '-100' } });
    fireEvent.blur(input);
    expect(screen.getByText('Beloppet kan inte vara negativt')).toBeInTheDocument();
    expect(input).toHaveAttribute('aria-invalid', 'true');

    fireEvent.change(input, { target: { value: 'tolv' } });
    fireEvent.blur(input);
    expect(screen.getByText('Ange ett belopp, t.ex. 990 eller 1 990,50.')).toBeInTheDocument();
  });
});
