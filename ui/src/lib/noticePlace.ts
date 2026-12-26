// Where the cards stand. Their place is the top right, under the bell; but a card never lies on what a page is used with:
// a button, a tab, a field, a picture, a player, the timeline, the line that says what is happening.
//
// Invariants
// - No place is better than a wrong one: `spot` gives null when nothing is free, never a place that covers something.
//   Test: notice-place.test.ts "gives no place rather than a wrong one".
// - A page that is full gets one line instead of a card, first where nothing at all is (the free part of the toolbar),
//   and the answer to what the person just did may take the place of the page's title for its few seconds. Test:
//   notice-place.test.ts "one line when there is no room for a card".
export interface Box { left: number; top: number; right: number; bottom: number }
/** A strip of the window the cards may stand in, from `top` to `bottom`. */
export interface Strip extends Box { /** only its very top counts, not a gap further down */ corner?: boolean; /** the distance to keep here, when it is not the usual one */ gap?: number }
export interface Place { left: number; width: number; top: number; /** the free height from `top` on */ room: number }

const meets = (a: Box, b: Box) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

/** The free stretches of a strip, from the top down, `gap` away from everything in it. */
export function gaps(strip: Strip, blocks: Box[], gap: number): Place[] {
  const out: Place[] = [];
  const add = (top: number, bottom: number) => { if (bottom > top) out.push({ left: strip.left, width: strip.right - strip.left, top, room: bottom - top }); };
  let y = strip.top;
  for (const b of blocks.filter((x) => meets(x, strip)).sort((a, c) => a.top - c.top)) {
    add(y, Math.min(b.top - gap, strip.bottom));
    y = Math.max(y, b.bottom + gap);
  }
  add(y, strip.bottom);
  return strip.corner ? out.filter((g) => g.top === strip.top) : out;
}

/** Where a card stood is kept while it is free there: it does not jump. */
export function choose(strips: Strip[], blocks: Box[], need: number, gap: number, now: Place | null = null): Place | null {
  const all = strips.flatMap((s) => gaps(s, blocks, s.gap ?? gap));
  const same = now && all.find((g) => g.left === now.left && g.width === now.width && g.top <= now.top && g.top + g.room >= now.top + need);
  if (same) return { ...now, room: same.top + same.room - now.top };
  return all.find((g) => g.room >= need) ?? null;
}

export interface Field {
  /** Where a whole card may stand, and where one line of it may, in the order they are liked. */
  card: Strip[];
  line: Strip[];
  /** The page's title: one line may cover it for a few seconds, when it answers what the person just did. */
  title: Strip[];
  /** Never covered. */
  hard: Box[];
  /** The rows of a list: covered only when there is no other place. */
  rows: Box[];
}
export interface Ask {
  /** The height of the whole card and of its one line. */
  card: number;
  line: number;
  gap: number;
  /** It is one line already: it does not grow again under somebody's eyes. */
  slim: boolean;
  /** It answers what the person just did. */
  answer: boolean;
  now: Place | null;
}
export interface Spot { place: Place; slim: boolean }

/** The place for the newest card on a page, whole or as one line; null when there is none and the bell has to do. */
export function spot(f: Field, ask: Ask): Spot | null {
  const all = [...f.hard, ...f.rows];
  const tries: [strips: Strip[], blocks: Box[], slim: boolean][] = [[f.card, all, false], [f.line, all, true], [f.card, f.hard, false], [f.line, f.hard, true], [ask.answer ? f.title : [], f.hard, true]];
  for (const [strips, blocks, slim] of tries) {
    if (ask.slim && !slim) continue;
    const place = choose(strips, blocks, slim ? ask.line : ask.card, ask.gap, ask.slim === slim ? ask.now : null);
    if (place) return { place, slim };
  }
  return null;
}
