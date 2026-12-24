// Where the cards stand. Their place is the top right, under the bell; but a card never lies on what a page is used with
// (Keep and Reject, Apply, Run, the player, the timeline). This finds the free place nearest to that corner.
export interface Box { left: number; top: number; right: number; bottom: number }
/** A strip of the window the cards may stand in, from `top` to `bottom`. */
export interface Strip extends Box { /** only its very top counts, not a gap further down */ corner?: boolean }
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

/**
 * The first free place that holds the newest card, `need` pixels high. `strips` come in the order they are liked; `soft`
 * is left free too when that is possible. Cards that stand somewhere (`now`) stay there while it is free. When nothing
 * is high enough it is the highest one there is, and the card scrolls in it.
 */
export function choose(strips: Strip[], hard: Box[], soft: Box[], need: number, gap: number, now: Place | null = null): Place | null {
  for (const blocks of [[...hard, ...soft], hard]) {
    const all = strips.flatMap((s) => gaps(s, blocks, gap));
    const same = now && all.find((g) => g.left === now.left && g.width === now.width && g.top <= now.top && g.top + g.room >= now.top + need);
    if (same) return { ...now!, room: same.top + same.room - now!.top };
    const fit = all.find((g) => g.room >= need);
    if (fit) return fit;
  }
  return strips.flatMap((s) => gaps(s, hard, gap)).reduce<Place | null>((a, g) => (!a || g.room > a.room ? g : a), null);
}
