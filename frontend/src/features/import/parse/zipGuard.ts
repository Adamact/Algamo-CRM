import { unzipSync } from 'fflate';

import { MAX_UNCOMPRESSED_BYTES, ParseError } from './types';

/**
 * Refuses a workbook whose parts declare more than `limit` bytes unzipped, before any
 * part is inflated (a zip bomb). Declared sizes can lie, so the worker's 60-second
 * timeout is the real backstop; this check catches the obvious ones cheaply.
 */
export function checkZipSizes(bytes: Uint8Array, limit = MAX_UNCOMPRESSED_BYTES): void {
  let total = 0;
  try {
    unzipSync(bytes, {
      filter: (file) => {
        total += file.originalSize;
        if (total > limit) throw new ParseError('unreadable');
        return false; // read the directory only; inflate nothing
      },
    });
  } catch (error) {
    throw error instanceof ParseError ? error : new ParseError('unreadable');
  }
}
