import { describe, expect, it } from 'vitest';
import { ApiError, Client } from '../../src/lib/api';
import { resumeUpload, RETRIES, type ChunkPort } from '../../src/lib/upload';

/** A serve in memory: keeps what arrived, drops a chunk halfway when told to. */
function fakeServe(start = 0) {
  let have = start;
  const sent: string[] = [];
  let dropNext = 0;
  const port: ChunkPort = {
    status: async () => ({ offset: have, done: false }),
    send: async (blob, first, last, total, progress) => {
      sent.push(`${first}-${last}/${total}`);
      if (first !== have) throw new ApiError(416, null);
      if (dropNext) { dropNext--; have += Math.floor(blob.size / 2); progress(Math.floor(blob.size / 2)); throw new ApiError(0, null); }
      progress(blob.size);
      have = last + 1;
    },
    wait: async () => {},
  };
  return { port, sent, drop: (n = 1) => (dropNext = n), have: () => have };
}

describe('resumable upload', () => {
  it('sends the file in chunks and reports progress up to the total', async () => {
    const s = fakeServe();
    const seen: number[] = [];
    await resumeUpload(new Blob([new Uint8Array(25)]), s.port, (n, total) => { expect(total).toBe(25); seen.push(n); }, 10);
    expect(s.sent).toEqual(['0-9/25', '10-19/25', '20-24/25']);
    expect(seen.at(-1)).toBe(25);
    expect(seen).toEqual([...seen].sort((a, b) => a - b)); // progress never goes back
  });
  it('goes on from what arrived after a dropped connection', async () => {
    const s = fakeServe();
    s.drop();
    await resumeUpload(new Blob([new Uint8Array(20)]), s.port, () => {}, 10);
    expect(s.sent).toEqual(['0-9/20', '5-14/20', '15-19/20']); // the retry asks where it got and sends from there
    expect(s.have()).toBe(20);
  });
  it('starts where an earlier page or serve left the upload', async () => {
    const s = fakeServe(12);
    const seen: number[] = [];
    await resumeUpload(new Blob([new Uint8Array(20)]), s.port, (n) => seen.push(n), 10);
    expect(s.sent).toEqual(['12-19/20']);
    expect(seen[0]).toBe(12);
  });
  it('gives up after its retries, and at once on a refusal or a cancel', async () => {
    const s = fakeServe();
    s.drop(RETRIES + 1);
    await expect(resumeUpload(new Blob([new Uint8Array(20)]), s.port, () => {}, 10)).rejects.toBeInstanceOf(ApiError);
    const refused: ChunkPort = { status: async () => ({ offset: 0, done: false }), send: async () => { throw new ApiError(507, null); }, wait: async () => {} };
    await expect(resumeUpload(new Blob([new Uint8Array(20)]), refused, () => {}, 10)).rejects.toMatchObject({ status: 507 });
    const done: ChunkPort = { ...refused, status: async () => ({ offset: 0, done: true }) };
    await expect(resumeUpload(new Blob([new Uint8Array(20)]), done, () => {}, 10)).rejects.toMatchObject({ status: 409 });
    let calls = 0;
    const cancelled: ChunkPort = { ...refused, send: async () => { calls++; throw new ApiError(0, null); }, stopped: () => true };
    await expect(resumeUpload(new Blob([new Uint8Array(20)]), cancelled, () => {}, 10)).rejects.toBeInstanceOf(ApiError);
    expect(calls).toBe(1);
  });
  it('says where it stands when the connection goes, and is done when only the last answer was lost', async () => {
    const s = fakeServe();
    const paused: number[] = [];
    s.drop();
    await resumeUpload(new Blob([new Uint8Array(20)]), { ...s.port, paused: (n) => paused.push(n) }, () => {}, 10);
    expect(paused).toEqual([0]); // what is known to be there, not what was on its way
    let there = false, sends = 0;
    const lost: ChunkPort = { status: async () => ({ offset: 0, done: there }), send: async () => { sends++; there = true; throw new ApiError(0, null); }, wait: async () => {} };
    await resumeUpload(new Blob([new Uint8Array(5)]), lost, () => {}, 10);
    expect(sends).toBe(1); // not sent again from the start
  });
  it('is used only when serve says it resumes', async () => {
    const c = new Client({ base: 'http://127.0.0.1:8765/', fetch: (async () => new Response('{}')) as typeof fetch });
    expect(c.resumable).toBe(false);
  });
});
