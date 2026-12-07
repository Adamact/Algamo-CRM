/**
 * The import parser's Web Worker (#55). The file is read here and nowhere else: no
 * network request, no IndexedDB or localStorage; the main thread only gets the cells.
 */
import { inspectBytes, readSheetBytes } from './parse';
import type { WorkerRequest, WorkerResponse } from './protocol';
import { acceptFile, ParseError } from './types';

interface WorkerScope {
  onmessage: ((event: MessageEvent<WorkerRequest>) => void) | null;
  postMessage(message: WorkerResponse): void;
}

const scope = self as unknown as WorkerScope;

async function handle(request: WorkerRequest): Promise<WorkerResponse> {
  try {
    acceptFile(request.file.name, request.file.size);
    const bytes = new Uint8Array(await request.file.arrayBuffer());
    const result =
      request.op === 'inspect'
        ? await inspectBytes(request.file.name, bytes)
        : readSheetBytes(request.file.name, bytes, request.options);
    return { id: request.id, ok: true, result };
  } catch (error) {
    return {
      id: request.id,
      ok: false,
      code: error instanceof ParseError ? error.code : 'unreadable',
    };
  }
}

scope.onmessage = (event) => {
  void handle(event.data).then((response) => scope.postMessage(response));
};
