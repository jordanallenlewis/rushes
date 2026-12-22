import { describe, expect, it } from 'vitest';
import { finishMark, markFromDecision, marksAt, pictureRect, shapeFrom } from '../../src/lib/noteMark';
import { addNote, emptyFeedback, fromFeedback, toFeedback } from '../../src/lib/reviewModel';
import type { EdlPiece } from '../../src/lib/types';

const pieces: EdlPiece[] = [
  { src0: 1, src1: 3, out0: 0, out1: 2, f0: 0, f1: 60, rush: 'main' },
  { src0: 5, src1: 9, out0: 2, out1: 6, f0: 60, f1: 180, rush: 'main' },
];
const lt = { id: 'graphic:lower-third:4a7c19e2b0', box: { x: 0.04, y: 0.74, w: 0.36, h: 0.14 } };
const cam = { id: 'overlay:camoverlay:9b3e2d7a41', box: { x: 0.755, y: 0.6, w: 0.22, h: 0.375 } };

describe('a note drawn on the frame (#601)', () => {
  it('a drag on the picture is a shape in frame fractions, clamped to the frame', () => {
    const r = { left: 100, top: 50, width: 800, height: 450 } as DOMRect;
    expect(shapeFrom('circle', r, { x: 140, y: 380 }, { x: 420, y: 470 })).toEqual({ shape: 'circle', x0: 0.05, y0: 0.7333, x1: 0.4, y1: 0.9333 });
    expect(shapeFrom('arrow', r, { x: 0, y: 0 }, { x: 2000, y: 100 })).toEqual({ shape: 'arrow', x0: 0, y0: 0, x1: 1, y1: 0.1111 });
  });
  it('on a reframed (vertical) or cropped master, the shape is in fractions of the picture, not of its bars', () => {
    const stage = { left: 0, top: 0, width: 1600, height: 900 } as DOMRect;
    const pic = pictureRect(stage, 9 / 16); // a 9:16 master pillarboxed in the 16:9 stage
    expect(pic).toEqual({ left: 546.875, top: 0, width: 506.25, height: 900 });
    // a circle over the left half of the vertical picture, dragged from its top left corner
    expect(shapeFrom('circle', pic, { x: 546.875, y: 0 }, { x: 800, y: 450 })).toEqual({ shape: 'circle', x0: 0, y0: 0, x1: 0.5, y1: 0.5 });
    // a drag that starts on the bar is clamped to the picture's edge
    expect(shapeFrom('box', pic, { x: 100, y: 450 }, { x: 800, y: 900 }).x0).toBe(0);
    // a 4:3 crop in a 16:9 stage, and a wider picture letterboxed
    expect(pictureRect(stage, 4 / 3)).toEqual({ left: 200, top: 0, width: 1200, height: 900 });
    const wide = pictureRect(stage, 2.4);
    expect([wide.left, wide.top, wide.width, wide.height].map((v) => Math.round(v * 1000) / 1000)).toEqual([0, 116.667, 1600, 666.667]);
    expect(pictureRect(stage, 16 / 9)).toEqual(stage);
    expect(pictureRect(stage, undefined)).toEqual(stage); // before the video's size is known
  });
  it('carries the source time, the version and the decisions on screen, the one under the shape first', () => {
    const m = finishMark({ shape: 'circle', x0: 0.05, y0: 0.72, x1: 0.38, y1: 0.9 }, { t: 3, pieces, version: 'master', boxes: [cam, lt], onScreen: ['cut:aa', cam.id, lt.id] });
    expect(m.src).toBe(6);
    expect(m.version).toBe('master');
    expect(m.decisions).toEqual([lt.id, 'cut:aa', cam.id]);
    // an arrow points with its head
    const a = finishMark({ shape: 'arrow', x0: 0.5, y0: 0.2, x1: 0.85, y1: 0.8 }, { t: 3, pieces, version: 'draft', boxes: [cam, lt], onScreen: [lt.id, cam.id] });
    expect(a.decisions?.[0]).toBe(cam.id);
  });
  it('with the keyboard, the decision picked in the list is the mark: its box, or the whole frame', () => {
    expect(markFromDecision(lt.id, { t: 1, pieces, version: 'master', boxes: [lt], onScreen: ['cut:aa', lt.id] })).toEqual({
      shape: 'box', x0: 0.04, y0: 0.74, x1: 0.4, y1: 0.88, src: 2, version: 'master', decisions: [lt.id, 'cut:aa'],
    });
    expect(markFromDecision('caption:bb', { t: 1, pieces, version: 'master', boxes: [], onScreen: ['caption:bb'] })).toMatchObject({ x0: 0, y0: 0, x1: 1, y1: 1, decisions: ['caption:bb'] });
  });
  it('round-trips through the feedback file, and shows again on the same frame', () => {
    const mark = finishMark({ shape: 'box', x0: 0.1, y0: 0.1, x1: 0.3, y1: 0.3 }, { t: 4.2, pieces, version: 'master', boxes: [], onScreen: [] });
    const fb = toFeedback(addNote(emptyFeedback(), 4.2, 'hold this', mark));
    expect(fb.notes?.[0]).toEqual({ t: 4.2, text: 'hold this', mark });
    const back = fromFeedback(JSON.parse(JSON.stringify(fb)));
    expect(marksAt(back.notes, 4.2)).toEqual([back.notes[0]]);
    expect(marksAt(back.notes, 4.25)).toEqual([back.notes[0]]); // within a frame or so of the paused frame
    expect(marksAt(back.notes, 4.6)).toEqual([]);
    expect(marksAt(fromFeedback({ notes: [{ t: 4.2, text: 'plain' }] }).notes, 4.2)).toEqual([]);
  });
});
