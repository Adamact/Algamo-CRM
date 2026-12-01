import type { AttestroTierHint } from '@/api/meta';

/**
 * The suggested Attestro plan for an invoice volume (#48); the mirror of
 * crm.kunder.attestro_tier.suggest_attestro_tier, tested with the same vectors
 * (tests/fixtures/attestro_tier_cases.json). The tiers come from the server's hint.
 */
export function suggestAttestroTier(
  invoicesPerMonth: number | null | undefined,
  hint: Pick<AttestroTierHint, 'tiers' | 'above'>,
): string | null {
  if (invoicesPerMonth === null || invoicesPerMonth === undefined || invoicesPerMonth <= 0) {
    return null;
  }
  for (const tier of hint.tiers) {
    if (invoicesPerMonth <= tier.max) return tier.value;
  }
  return hint.above;
}
