import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { amountInput, parseSwedishAmount } from '@/lib/money';

/** The largest amount the API stores, in öre (crm.domain.money.MAX_MINOR). */
const MAX_MINOR = 10 ** 15;

export type AmountParse =
  { ok: true; minor: number | null } | { ok: false; reason: 'negative' | 'invalid' };

/**
 * A typed amount in öre: "12 500" → 1 250 000, "12 500,50" → 1 250 050, "12500" and
 * "12 500 kr" too; empty is no amount. Negative amounts and anything else are refused.
 */
export function parseAmountInput(text: string): AmountParse {
  const trimmed = text.trim();
  if (!trimmed) return { ok: true, minor: null };
  // "-", the minus sign U+2212 and the en dash people type for it.
  if (/^[-−–]/.test(trimmed)) return { ok: false, reason: 'negative' };
  const minor = parseSwedishAmount(trimmed);
  if (minor === null || minor > MAX_MINOR) return { ok: false, reason: 'invalid' };
  return { ok: true, minor };
}

interface AmountInputProps {
  id: string;
  value: string;
  onChange: (text: string) => void;
  disabled?: boolean;
  /** Show the parse error now (after a submit), not only after leaving the field. */
  validate?: boolean;
  /** A message from the API for this field. */
  serverError?: string | null;
}

/**
 * Belopp (#120): Swedish amounts as people type them. On blur a valid amount is written
 * back as "12 500,50"; an invalid one says why. The form sends `parseAmountInput(value)`.
 */
export function AmountInput({
  id,
  value,
  onChange,
  disabled = false,
  validate = false,
  serverError = null,
}: AmountInputProps) {
  const { t } = useTranslation();
  const [touched, setTouched] = useState(false);
  const parsed = parseAmountInput(value);
  const local =
    (touched || validate) && !parsed.ok
      ? parsed.reason === 'negative'
        ? t('quotes.errors.amountNegative')
        : t('deals.invalidAmount')
      : null;
  const message = local ?? serverError;
  const errorId = `${id}-error`;

  return (
    <>
      <input
        id={id}
        inputMode="decimal"
        autoComplete="off"
        value={value}
        disabled={disabled}
        aria-invalid={message ? true : undefined}
        aria-describedby={message ? errorId : undefined}
        onChange={(event) => {
          setTouched(false);
          onChange(event.target.value);
        }}
        onBlur={() => {
          setTouched(true);
          if (parsed.ok) onChange(amountInput(parsed.minor));
        }}
      />
      {message && (
        <span id={errorId} className="company-form__error">
          {message}
        </span>
      )}
    </>
  );
}
