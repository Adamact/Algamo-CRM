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
  // The planner (#59).
  in_batch_duplicate: 'imports.review.issues.in_batch_duplicate',
  in_batch_conflict: 'imports.review.issues.in_batch_conflict',
  possible_duplicate: 'imports.review.issues.possible_duplicate',
  ambiguous_match: 'imports.review.issues.ambiguous_match',
  linked_by_name: 'imports.review.issues.linked_by_name',
  company_not_found: 'imports.review.issues.company_not_found',
  company_ambiguous: 'imports.review.issues.company_ambiguous',
  override_record_missing: 'imports.review.issues.override_record_missing',
} as const;

const PLACE_KEYS = {
  row: 'imports.review.place.row',
  file: 'imports.review.place.file',
  sheet: 'imports.review.place.sheet',
} as const;

type IssueKey =
  | (typeof ISSUE_KEYS)[keyof typeof ISSUE_KEYS]
  | (typeof PLACE_KEYS)[keyof typeof PLACE_KEYS]
  | 'imports.review.issues.unknown'
  | 'imports.review.issues.possible_duplicate_row';

type Translate = (key: IssueKey, options: Record<string, unknown>) => string;

function isKnown(code: string): code is keyof typeof ISSUE_KEYS {
  return Object.hasOwn(ISSUE_KEYS, code);
}

/** The file (and sheet) a row is in, to say "rad 12" for a row of the same file. */
export interface RowPlace {
  file: string;
  sheet: string | null;
}

/**
 * "rad 12", or "kunder_2023.xlsx › Blad1 › rad 12" when the other row is in another file
 * or sheet than `here` (#59: the planner's `{row, file, sheet}`).
 */
export function placeText(
  params: Record<string, unknown>,
  here: RowPlace | undefined,
  t: Translate,
): string {
  const row = params.row;
  const file = typeof params.file === 'string' ? params.file : null;
  const sheet = typeof params.sheet === 'string' ? params.sheet : null;
  if (!file || (here && here.file === file && here.sheet === sheet)) {
    return t(PLACE_KEYS.row, { row });
  }
  return sheet ? t(PLACE_KEYS.sheet, { row, file, sheet }) : t(PLACE_KEYS.file, { row, file });
}

function candidateNames(params: Record<string, unknown>): string {
  const candidates = Array.isArray(params.candidates) ? params.candidates : [];
  return candidates
    .map((candidate: unknown) =>
      candidate && typeof candidate === 'object' && 'name' in candidate
        ? String((candidate as { name: unknown }).name)
        : '',
    )
    .filter(Boolean)
    .join(', ');
}

/** "Ogiltig e-postadress"; an unknown code still says that something is wrong. */
export function issueMessage(issue: StagedRowIssue, t: Translate, here?: RowPlace): string {
  const params: Record<string, unknown> = { ...issue.params };
  if ('row' in params) params.place = placeText(params, here, t);
  if (issue.code === 'ambiguous_match') params.names = candidateNames(params);
  if (issue.code === 'possible_duplicate' && 'row' in params) {
    return t('imports.review.issues.possible_duplicate_row', params);
  }
  if (isKnown(issue.code)) return t(ISSUE_KEYS[issue.code], params);
  return t('imports.review.issues.unknown', { code: issue.code });
}

/** The worst severity among issues, or null. */
export function worstSeverity(issues: readonly StagedRowIssue[]): 'error' | 'warning' | null {
  if (issues.some((issue) => issue.severity === 'error')) return 'error';
  if (issues.some((issue) => issue.severity === 'warning')) return 'warning';
  return null;
}
