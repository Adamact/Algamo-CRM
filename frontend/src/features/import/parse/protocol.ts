import type { FileInspection, ParseErrorCode, ReadOptions, SheetData } from './types';

/** Messages between parseClient (main thread) and parse.worker. */

export type WorkerRequestBody =
  { op: 'inspect'; file: File } | { op: 'read'; file: File; options: ReadOptions };

export type WorkerRequest = WorkerRequestBody & { id: number };

export type WorkerResult = FileInspection | SheetData;

export type WorkerResponse =
  { id: number; ok: true; result: WorkerResult } | { id: number; ok: false; code: ParseErrorCode };
