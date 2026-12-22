// A note drawn on the frame (#601): a circle, box or arrow in fractions of the picture, the take time and the version
// it was drawn on, and the decisions on screen there, the one it points at first. Apply sends a local note to that
// decision ("no b-roll here" on the insert it circles); the agent gets the shape with the note.
import type { Box, EdlPiece, FeedbackNote, NoteMark, NoteShape } from './types';

export interface MarkContext {
  /** Edit time of the paused frame. */
  t: number;
  pieces: EdlPiece[];
  version: string;
  /** The boxes on the picture at t (graphics, the camera), to tell which one a shape points at. */
  boxes: { id: string; box: Box }[];
  /** Every decision on screen at t, in the review list's order. */
  onScreen: string[];
}

const r4 = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 1e4) / 1e4;

type Rect = Pick<DOMRect, 'left' | 'top' | 'width' | 'height'>;

/** Where the picture sits in `box` when it is shown whole (`object-fit: contain`): a vertical or cropped master is
 * pillarboxed in the 16:9 stage, a wider one letterboxed. `aspect` is the video's width / height (unknown: `box`). */
export function pictureRect(box: Rect, aspect: number | undefined): Rect {
  if (!aspect || !Number.isFinite(aspect) || box.width <= 0 || box.height <= 0) return box;
  const fits = box.width / box.height;
  if (Math.abs(aspect - fits) < 1e-6) return box;
  if (aspect < fits) {
    const width = box.height * aspect;
    return { left: box.left + (box.width - width) / 2, top: box.top, width, height: box.height };
  }
  const height = box.width / aspect;
  return { left: box.left, top: box.top + (box.height - height) / 2, width: box.width, height };
}

/** The shape a drag from `a` to `b` (client pixels) draws on the picture `rect`. */
export function shapeFrom(shape: NoteShape, rect: Rect, a: { x: number; y: number }, b: { x: number; y: number }) {
  const fx = (x: number) => r4((x - rect.left) / Math.max(1, rect.width));
  const fy = (y: number) => r4((y - rect.top) / Math.max(1, rect.height));
  return { shape, x0: fx(a.x), y0: fy(a.y), x1: fx(b.x), y1: fy(b.y) };
}

function srcAt(pieces: EdlPiece[], t: number): number | undefined {
  const p = pieces.find((x) => t >= x.out0 && t < x.out1) ?? (pieces.length && Math.abs(t - pieces[pieces.length - 1].out1) < 1e-6 ? pieces[pieces.length - 1] : undefined);
  return p ? Math.round((p.src0 + (t - p.out0)) * 1000) / 1000 : undefined;
}

function finish(shape: Pick<NoteMark, 'shape' | 'x0' | 'y0' | 'x1' | 'y1'>, first: string[], c: MarkContext): NoteMark {
  const src = srcAt(c.pieces, c.t);
  const decisions = [...new Set([...first, ...c.onScreen])].slice(0, 16);
  return { ...shape, ...(src !== undefined ? { src } : {}), version: c.version, ...(decisions.length ? { decisions } : {}) };
}

/** The mark of a drawn shape: an arrow points with its head, a circle or a box with its centre. */
export function finishMark(shape: Pick<NoteMark, 'shape' | 'x0' | 'y0' | 'x1' | 'y1'>, c: MarkContext): NoteMark {
  const [px, py] = shape.shape === 'arrow' ? [shape.x1, shape.y1] : [(shape.x0 + shape.x1) / 2, (shape.y0 + shape.y1) / 2];
  const under = c.boxes.filter(({ box: b }) => px >= b.x && px <= b.x + b.w && py >= b.y && py <= b.y + b.h).map((b) => b.id);
  return finish(shape, under, c);
}

/** With the keyboard: the decision picked in the list is what the note points at (its box, else the whole frame). */
export function markFromDecision(id: string, c: MarkContext): NoteMark {
  const b = c.boxes.find((x) => x.id === id)?.box;
  const shape = b ? { shape: 'box' as const, x0: r4(b.x), y0: r4(b.y), x1: r4(b.x + b.w), y1: r4(b.y + b.h) } : { shape: 'box' as const, x0: 0, y0: 0, x1: 1, y1: 1 };
  return finish(shape, [id], c);
}

const FRAME_S = 0.08; // s: a mark shows again on the frame it was drawn on (a frame or two either side)

/** The notes drawn on the frame at `t`. */
export function marksAt(notes: FeedbackNote[], t: number): FeedbackNote[] {
  return notes.filter((n) => n.mark && Math.abs(n.t - t) <= FRAME_S);
}
