import { createParseClient, type ParseClient } from '@/features/import/parse/parseClient';

let client: ParseClient | null = null;

/** The wizard's parse client: one worker, started on the first file. */
export function getParseClient(): ParseClient {
  client ??= createParseClient();
  return client;
}
