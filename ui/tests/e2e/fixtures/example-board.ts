// A small fixed board for the player: two recordings ("talk" in two light-copy files, "field" in one), 12 cuts, one of
// them across a file boundary. Times are seconds; `from` is time in the recording.
import type { Picture, PlayBoard, Shot } from '../../../src/lib/boardPlayer';

export const FPS = 30;
/** Every light-copy file of the test, with the number drawn into its pictures (see media.ts). */
export const FILES = [
  { name: 'talk0.mp4', code: 1, seconds: 30 },
  { name: 'talk1.mp4', code: 2, seconds: 12 },
  { name: 'field0.mp4', code: 3, seconds: 20 },
];

/** [picture's recording, from, length]; the voice is always the talk. */
const PLAN: [string, number, number][] = [
  ['talk', 2, 1.2], ['field', 1, 1], ['talk', 5, 1], ['field', 6, 0.8], ['talk', 9, 1.2], ['field', 3, 1], ['talk', 29, 2], // crosses into talk1
  ['field', 10, 1], ['talk', 14, 1], ['field', 0, 1], ['talk', 33, 1.2], ['field', 14, 1],
];

export function exampleBoard(): PlayBoard {
  let at = 0;
  const shots: Shot[] = PLAN.map(([source, from, dur], i) => {
    const picture: Picture = { kind: 'video', source, from, still: 'still.svg' };
    const shot = { at: +at.toFixed(3), dur, voice: { source: 'talk', from: source === 'talk' ? from : 16 + i }, picture };
    at += dur;
    return shot;
  });
  return {
    width: 16, height: 9, fps: FPS,
    sources: {
      talk: { light: ['talk0.mp4', 'talk1.mp4'], chunk: 30, voice: 'talk.wav' },
      field: { light: ['field0.mp4'], chunk: 30 },
    },
    shots,
  };
}
