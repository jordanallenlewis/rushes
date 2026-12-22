// A large file goes up in chunks that resume (#44): serve keeps what arrived (PUT with Content-Range), says how far it
// got (GET of the same URL), and publishes the file after the last chunk. A dropped chunk is retried from there, and
// dropping the same file again after a reload (or a restarted serve) goes on from the bytes already sent.
import { ApiError } from './api';

/** Files above this go up in chunks of this size; smaller ones in one request. */
export const CHUNK = 8 * 1024 * 1024;
export const RETRIES = 5;
const OTHER = { kind: 'locked', message: 'a larger file of that name is part sent', fix: 'rename the file, or remove the hidden .<name>.resume in the take folder' };
const TAKEN = { kind: 'locked', message: 'a file of that name is in the take already', fix: 'rename the file, or remove the one in the take folder' };

export interface ChunkPort {
  /** Bytes of the file that have arrived (`done`: the file is in the take already). */
  status(): Promise<{ offset: number; done: boolean }>;
  /** Send bytes first..last (inclusive) of a `total`-byte file; `sent` reports bytes of this chunk sent so far. */
  send(blob: Blob, first: number, last: number, total: number, sent: (n: number) => void): Promise<void>;
  wait?(ms: number): Promise<void>;
  /** True once the person cancelled: no retry after that. */
  stopped?(): boolean;
}

/** Retried: the connection dropped (status 0), the chunk ended short (400) or was out of place (416), serve busy (429). */
const retryable = (e: unknown) => e instanceof ApiError && [0, 400, 416, 429].includes(e.status);

/** Upload `file` through `port` from wherever it got; `progress(sent, total)` counts the bytes that arrived before. */
export async function resumeUpload(file: Blob, port: ChunkPort, progress: (sent: number, total: number) => void, chunk = CHUNK): Promise<void> {
  const total = file.size;
  const wait = port.wait ?? ((ms: number) => new Promise<void>((ok) => setTimeout(ok, ms)));
  let { offset, done } = await port.status();
  if (done) throw new ApiError(409, { rushes_json: 1, command: 'serve upload', ok: false, data: null, warnings: [], error: TAKEN });
  if (offset > total) throw new ApiError(409, { rushes_json: 1, command: 'serve upload', ok: false, data: null, warnings: [], error: OTHER });
  progress(offset, total);
  let tries = 0;
  while (offset < total) {
    const last = Math.min(total, offset + chunk) - 1;
    try {
      await port.send(file.slice(offset, last + 1), offset, last, total, (n) => progress(offset + n, total));
      offset = last + 1;
      tries = 0;
      progress(offset, total);
    } catch (e) {
      if (!retryable(e) || port.stopped?.() || ++tries > RETRIES) throw e;
      await wait(Math.min(8000, 500 * 2 ** (tries - 1)));
      ({ offset } = await port.status());
      progress(offset, total);
    }
  }
}
