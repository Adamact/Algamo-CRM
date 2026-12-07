import type { WorkerRequest, WorkerRequestBody, WorkerResponse, WorkerResult } from './protocol';
import {
  acceptFile,
  type FileInspection,
  ParseError,
  type ParseErrorCode,
  PARSE_TIMEOUT_MS,
  type ReadOptions,
  type SheetData,
} from './types';

/** What the import wizard shows for each refusal. */
export const PARSE_ERROR_KEYS = {
  unsupported_type: 'imports.parse.unsupportedType',
  too_large: 'imports.parse.tooLarge',
  unreadable: 'imports.parse.unreadable',
} as const satisfies Record<ParseErrorCode, string>;

/** The part of a Worker the client uses (a fake in tests). */
export interface WorkerLike {
  onmessage: ((event: MessageEvent<WorkerResponse>) => void) | null;
  onerror: ((event: ErrorEvent) => void) | null;
  postMessage(message: WorkerRequest): void;
  terminate(): void;
}

export interface ParseClient {
  inspectFile(file: File): Promise<FileInspection>;
  readSheet(file: File, options?: ReadOptions): Promise<SheetData>;
  /** Stops any parse and drops the worker and its file; pending calls reject with AbortError. */
  cancel(): void;
}

function createParseWorker(): WorkerLike {
  return new Worker(new URL('./parse.worker.ts', import.meta.url), {
    type: 'module',
  }) as unknown as WorkerLike;
}

interface Pending {
  resolve: (result: WorkerResult) => void;
  reject: (error: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}

/**
 * A typed wrapper around the parse worker. Type and size are checked before the file is
 * sent; a parse that runs longer than 60 seconds terminates the worker ("Filen kunde inte
 * läsas."), so a crafted file can never hang the tab. The next call starts a new worker.
 */
export function createParseClient({
  createWorker = createParseWorker,
  timeoutMs = PARSE_TIMEOUT_MS,
}: { createWorker?: () => WorkerLike; timeoutMs?: number } = {}): ParseClient {
  let worker: WorkerLike | null = null;
  let nextId = 1;
  const pending = new Map<number, Pending>();

  function stop(error: () => Error) {
    worker?.terminate();
    worker = null;
    for (const call of pending.values()) {
      clearTimeout(call.timer);
      call.reject(error());
    }
    pending.clear();
  }

  function running(): WorkerLike {
    if (worker) return worker;
    const started = createWorker();
    started.onmessage = (event) => {
      const call = pending.get(event.data.id);
      if (!call) return;
      pending.delete(event.data.id);
      clearTimeout(call.timer);
      if (event.data.ok) call.resolve(event.data.result);
      else call.reject(new ParseError(event.data.code));
    };
    started.onerror = () => stop(() => new ParseError('unreadable'));
    worker = started;
    return started;
  }

  function request(message: WorkerRequestBody): Promise<WorkerResult> {
    try {
      acceptFile(message.file.name, message.file.size);
    } catch (error) {
      return Promise.reject(error instanceof Error ? error : new ParseError('unreadable'));
    }
    const id = nextId;
    nextId += 1;
    return new Promise<WorkerResult>((resolve, reject) => {
      const timer = setTimeout(() => stop(() => new ParseError('unreadable')), timeoutMs);
      pending.set(id, { resolve, reject, timer });
      running().postMessage({ ...message, id });
    });
  }

  return {
    inspectFile: (file) => request({ op: 'inspect', file }) as Promise<FileInspection>,
    readSheet: (file, options = {}) => request({ op: 'read', file, options }) as Promise<SheetData>,
    cancel: () => stop(() => new DOMException('Cancelled', 'AbortError')),
  };
}
