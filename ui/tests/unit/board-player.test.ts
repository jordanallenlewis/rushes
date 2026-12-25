import { describe, expect, it } from 'vitest';
import { boardDuration, cuesOf, rateFor, soundPieces, wavLayout, type PlayBoard } from '../../src/lib/boardPlayer';

const board: PlayBoard = {
  width: 16, height: 9, fps: 30,
  sources: { a: { light: ['a0', 'a1'], chunk: 30, voice: 'a.wav' }, b: { light: ['b0'] } },
  shots: [
    { at: 0, dur: 4, voice: { source: 'a', from: 28 }, picture: { kind: 'video', source: 'a', from: 28 } },
    { at: 4, dur: 2, voice: { source: 'a', from: 32 }, picture: { kind: 'video', source: 'a', from: 32 }, join: { style: 'dissolve', s: 0.2 } },
  ],
  inserts: [{ at: 1, dur: 2, picture: { kind: 'video', source: 'b', from: 3 }, join: { style: 'dissolve', s: 0.2 }, leave: { style: 'dissolve', s: 0.2 } }],
};
const show = (b: PlayBoard) => cuesOf(b).map((c) => [c.z, +c.at0.toFixed(2), +c.at1.toFixed(2), c.url ?? c.kind, +c.media.toFixed(2)]);

describe('board player layout', () => {
  it('splits a shot at a light-copy file boundary and hides the speaker only while an insert covers it fully', () => {
    expect(show(board)).toEqual([
      [0, 0, 1.2, 'a0', 28],
      [1, 1, 3, 'b0', 3],
      [0, 2.8, 4, 'a1', 0.8], // 28 + 2.8 = 30.8 s: the second file
      [0, 4, 6, 'a1', 2],
    ]);
  });

  it('keeps the outgoing picture during a join, and only then', () => {
    expect(cuesOf(board).map((c) => c.hold)).toEqual([0, 0, 0.2, 0]);
  });

  it('keeps the speaker under an insert that does not fill the picture', () => {
    const b = { ...board, inserts: [{ ...board.inserts![0], box: [0.5, 0, 0.5, 0.5] as [number, number, number, number] }] };
    expect(cuesOf(b).filter((c) => c.z === 0).map((c) => c.url)).toEqual(['a0', 'a1', 'a1']);
  });

  it('joins sound that runs on in the same recording, so it gets no fade in the middle', () => {
    expect(soundPieces(board)).toEqual([{ url: 'a.wav', at: 0, dur: 6, from: 28 }]);
    expect(boardDuration(board)).toBe(6);
  });
});

describe('board player drift', () => {
  const frame = 1 / 30;
  it('leaves a picture within half a frame alone, steers a small drift by speed, seeks beyond six frames', () => {
    expect(rateFor(0.4 * frame, 30)).toBe(1);
    expect(rateFor(2 * frame, 30)).toBeLessThan(1);
    expect(rateFor(-2 * frame, 30)).toBeGreaterThan(1);
    expect(rateFor(5.9 * frame, 30)).toBeGreaterThanOrEqual(0.9);
    expect(rateFor(7 * frame, 30)).toBeNull();
  });
});

describe('board player sound ranges', () => {
  it('finds the samples of a WAV file behind other chunks', () => {
    const bytes = new Uint8Array(64);
    const v = new DataView(bytes.buffer);
    const tag = (at: number, s: string) => [...s].forEach((c, i) => (bytes[at + i] = c.charCodeAt(0)));
    tag(0, 'RIFF'); tag(8, 'WAVE'); tag(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, 24000, true); v.setUint16(34, 16, true); tag(36, 'LIST'); v.setUint32(40, 4, true); tag(48, 'data'); v.setUint32(52, 4800, true);
    expect(wavLayout(bytes.buffer)).toEqual({ rate: 24000, channels: 1, start: 56, bytes: 4800, size: 2, float: false });
    expect(() => wavLayout(new ArrayBuffer(16))).toThrow(/WAV/);
  });
});
