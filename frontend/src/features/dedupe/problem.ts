import i18n from '@/i18n';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';

/** Any failure as one Swedish sentence. */
export function problem(error: unknown): string {
  return error instanceof ApiError ? errorMessage(error) : i18n.t('errors.generic');
}
