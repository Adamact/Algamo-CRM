import i18n from '@/i18n';

/** API error codes the backend returns, mapped to Swedish catalog messages. */
const ERROR_KEYS = {
  internal_error: 'errors.internal_error',
  unauthorized: 'errors.unauthorized',
  forbidden: 'errors.forbidden',
  not_found: 'errors.not_found',
  conflict: 'errors.conflict',
  validation_error: 'errors.validation',
  rate_limited: 'errors.rate_limited',
  stale_write: 'tenancy.staleWrite',
} as const;

type KnownErrorCode = keyof typeof ERROR_KEYS;

function isKnownErrorCode(code: string): code is KnownErrorCode {
  return Object.hasOwn(ERROR_KEYS, code);
}

/** Swedish message for an API error code; unknown codes give "Något gick fel". */
export function errorMessage(error: { code: string }): string {
  if (isKnownErrorCode(error.code)) {
    return i18n.t(ERROR_KEYS[error.code]);
  }
  return i18n.t('errors.generic');
}
