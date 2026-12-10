import type { StagedRowIssue } from '@/api/imports';

/**
 * The server's issue codes (#53, `crm.normalize`) as catalog keys. The codes are
 * machine-readable; the Swedish text only lives in the catalog (R5).
 */
const ISSUE_KEYS = {
  required_missing: 'imports.review.issues.required_missing',
  invalid_email: 'imports.review.issues.invalid_email',
  several_emails: 'imports.review.issues.several_emails',
  invalid_domain: 'imports.review.issues.invalid_domain',
  invalid_linkedin_url: 'imports.review.issues.invalid_linkedin_url',
  invalid_org_number: 'imports.review.issues.invalid_org_number',
  org_number_is_personal_id: 'imports.review.issues.org_number_is_personal_id',
  invalid_date: 'imports.review.issues.invalid_date',
  ambiguous_date: 'imports.review.issues.ambiguous_date',
  invalid_amount: 'imports.review.issues.invalid_amount',
  ambiguous_amount: 'imports.review.issues.ambiguous_amount',
  negative_amount: 'imports.review.issues.negative_amount',
  invalid_boolean: 'imports.review.issues.invalid_boolean',
  phone_leading_zero_restored: 'imports.review.issues.phone_leading_zero_restored',
  phone_unparsed: 'imports.review.issues.phone_unparsed',
  too_long: 'imports.review.issues.too_long',
} as const;

type IssueKey = (typeof ISSUE_KEYS)[keyof typeof ISSUE_KEYS] | 'imports.review.issues.unknown';

type Translate = (key: IssueKey, options: Record<string, unknown>) => string;

function isKnown(code: string): code is keyof typeof ISSUE_KEYS {
  return Object.hasOwn(ISSUE_KEYS, code);
}

/** "Ogiltig e-postadress"; an unknown code still says that something is wrong. */
export function issueMessage(issue: StagedRowIssue, t: Translate): string {
  const params = { ...issue.params };
  if (isKnown(issue.code)) return t(ISSUE_KEYS[issue.code], params);
  return t('imports.review.issues.unknown', { code: issue.code });
}

/** The worst severity among issues, or null. */
export function worstSeverity(issues: readonly StagedRowIssue[]): 'error' | 'warning' | null {
  if (issues.some((issue) => issue.severity === 'error')) return 'error';
  if (issues.some((issue) => issue.severity === 'warning')) return 'warning';
  return null;
}
