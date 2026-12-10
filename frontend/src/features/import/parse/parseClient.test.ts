import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createParseClient, PARSE_ERROR_KEYS, type WorkerLike } from './parseClient';
import type { WorkerRequest, WorkerResponse } from './protocol';
import { MAX_FILE_BYTES, ParseError, PARSE_TIMEOUT_MS } from './types';

class FakeWorker implements WorkerLike {
  onmessage: ((event: MessageEvent<WorkerResponse>) => void) | null = null;
  onerror: ((event: ErrorEvent) => void) | null = null;
  readonly sent: WorkerRequest[] = [];
  terminated = false;

  postMessage(message: WorkerRequest) {
    this.sent.push(message);
  }

  terminate() {
    this.terminated = true;
  }

  reply(response: WorkerResponse) {
    this.onmessage?.({ data: response } as MessageEvent<WorkerResponse>);
  }
}

function setup() {
  const workers: FakeWorker[] = [];
  const client = createParseClient({
    createWorker: () => {
      const worker = new FakeWorker();
      workers.push(worker);
      return worker;
    },
  });
  return { client, workers };
}

const SHEET = { headers: ['Namn'], rows: [], warnings: [], headerRowIndex: 0, rowNumbers: [] };

function file(name: string, size = 10): File {
  const created = new File(['x'], name);
  Object.defineProperty(created, 'size', { value: size });
  return created;
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('parseClient', () => {
  it('refuses an unsupported type or a file over 15 MB without starting a worker', async () => {
    const { client, workers } = setup();
    await expect(client.inspectFile(file('kontakter.vcf'))).rejects.toMatchObject({
      code: 'unsupported_type',
    });
    await expect(client.readSheet(file('stor.xlsx', MAX_FILE_BYTES + 1))).rejects.toMatchObject({
      code: 'too_large',
    });
    expect(workers).toHaveLength(0);
    expect(PARSE_ERROR_KEYS.too_large).toBe('imports.parse.tooLarge');
  });

  it('answers each call with its own result and reuses the worker', async () => {
    const { client, workers } = setup();
    const first = client.readSheet(file('a.csv'), { delimiter: ';' });
    const second = client.readSheet(file('b.xlsx'), { sheetName: 'Kontakter' });
    const worker = workers[0] as FakeWorker;
    expect(workers).toHaveLength(1);
    expect(worker.sent.map((m) => [m.id, m.op, m.file.name])).toEqual([
      [1, 'read', 'a.csv'],
      [2, 'read', 'b.xlsx'],
    ]);
    worker.reply({ id: 2, ok: false, code: 'unreadable' });
    worker.reply({ id: 1, ok: true, result: SHEET });
    await expect(first).resolves.toEqual(SHEET);
    await expect(second).rejects.toBeInstanceOf(ParseError);
  });

  it('stops a parse after 60 seconds and starts a new worker next time', async () => {
    const { client, workers } = setup();
    const hanging = client.inspectFile(file('bomb.xlsx'));
    const outcome = hanging.catch((error: unknown) => error);
    vi.advanceTimersByTime(PARSE_TIMEOUT_MS - 1);
    expect(workers[0]?.terminated).toBe(false);
    vi.advanceTimersByTime(1);
    expect(await outcome).toMatchObject({ code: 'unreadable' });
    expect(workers[0]?.terminated).toBe(true);

    const next = client.readSheet(file('ok.csv'));
    expect(workers).toHaveLength(2);
    (workers[1] as FakeWorker).reply({ id: 2, ok: true, result: SHEET });
    await expect(next).resolves.toEqual(SHEET);
  });

  it('cancels: the worker and its file are dropped and the call rejects', async () => {
    const { client, workers } = setup();
    const call = client.readSheet(file('lista.csv'));
    client.cancel();
    await expect(call).rejects.toMatchObject({ name: 'AbortError' });
    expect(workers[0]?.terminated).toBe(true);
    // A late answer from the old worker changes nothing.
    (workers[0] as FakeWorker).reply({ id: 1, ok: true, result: SHEET });
  });

  it('fails pending calls when the worker crashes', async () => {
    const { client, workers } = setup();
    const call = client.inspectFile(file('lista.csv'));
    workers[0]?.onerror?.({} as ErrorEvent);
    await expect(call).rejects.toMatchObject({ code: 'unreadable' });
  });
});
