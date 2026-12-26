// The spoken words as large type in the sketch (#1047). The server places them with the rules of the render
// (src/rushes/storyboard/large_type.py); here they are only drawn: the framing of the speaker, the light falling off
// behind the words, and the words as they are said. The shade and the times are those of src/rushes/bigtype/place.py
// and src/rushes/stages/spokentype.py; ui/tests/unit/board-type.test.ts holds the figures both must agree on.

export interface TypeWord { text: string; d: number; level: string; x: number; y: number; width: number; size: number }
/** One block of words. `t`: when its first word is said in the recording; `dur` and `d`: seconds after that. */
export interface TypeBlock {
  t: number; t1: number; dur: number; n: number; text: string; big: number; lines: number[]; base: number;
  box: [number, number, number, number]; place: [number, number]; words: TypeWord[];
  side: number; view: [number, number, number]; face: [number, number, number, number] | null; dark: number;
  /** Seconds it comes later (or earlier) than its words are said, moved by a person. */
  late?: number;
  /** What a person changed about it. */
  edit?: TypeEdit;
}
export interface TypeEdit { text?: string; words?: number; big?: number; lines?: number[]; size?: number; place?: [number, number]; shift?: number; off?: true }
/** How the words look and move, from the server. */
export interface TypeStyle {
  width: number; height: number; fonts: string; tracking: number; ink: string; shade: string;
  appear_s: number; leave_s: number; blur_em: number; pause_s: number; open_s: number; ease_in_s: number; ease_out_s: number;
  lead_s: number; tail_s: number; join_s: number; making: boolean; problem?: string;
}
/** A block where it plays: `at` in the video, inside the part that runs from `from` to `to`. */
export interface PlacedBlock extends TypeBlock { at: number; from: number; to: number }
export interface PlayType { style: TypeStyle; blocks: PlacedBlock[]; fonts: { small: string; big: string } }

const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const fall = (u: number) => { const v = clamp(u); return v * v * (3 - 2 * v); };
const settle = (u: number) => 0.5 - 0.5 * Math.cos(Math.PI * clamp(u));

/** The block whose framing holds at `t`, how far the framing is on (0..1), and how much of the shade is there. */
export function typeAt(p: PlayType, t: number): { block: PlacedBlock; framed: number; shade: number } | null {
  const { style: s, blocks } = p;
  const before = blocks.filter((b) => b.at <= t).at(-1);
  const after = blocks.find((b) => b.at > t);
  if (before && t < before.at + before.dur) return { block: before, framed: 1, shade: 1 };
  const since = before ? t - before.at - before.dur : Infinity;
  const until = after ? after.at - t : Infinity;
  const joined = before && after && since + until + Math.max(0, before.dur - (before.t1 - before.t)) <= s.join_s; // from word to word
  // a cut between two blocks: the framing changes with the picture, not with the words
  const own = (b: PlacedBlock | undefined) => b && t >= b.from && t < b.to;
  if (joined) {
    const block = own(before) || !own(after) ? before : after;
    const back = settle(1 - since / s.ease_out_s), down = settle(1 - until / s.ease_in_s);
    const open = clamp((since + until - s.pause_s) / (s.open_s - s.pause_s));
    return { block, framed: 1, shade: 1 - open * (1 - Math.max(back, down)) };
  }
  // too close to a cut to glide: the framing is there from the cut on, or stays until it
  if (before && own(before)) {
    if (before.to - before.at - before.dur < s.tail_s) return { block: before, framed: 1, shade: 1 };
    if (since < s.tail_s) return glide(before, 1 - since / s.tail_s);
  }
  if (after && own(after)) {
    if (after.at - after.from < s.lead_s) return { block: after, framed: 1, shade: 1 };
    if (until < s.lead_s) return glide(after, 1 - until / s.lead_s);
  }
  return null;
}
const glide = (block: PlacedBlock, u: number) => ({ block, framed: settle(u), shade: settle(u) });

/** The speaker's picture moved and enlarged as the render frames it, as a CSS transform about the middle. */
export function framing([x, y, s]: [number, number, number], u: number): string {
  if (u <= 0) return '';
  const k = 1 / (1 - u + u / s); // the shown rectangle changes evenly
  const shift = (v: number) => (k * (0.5 - v * u) - 0.5) * 100;
  return `translate(${shift(x).toFixed(3)}%, ${shift(y).toFixed(3)}%) scale(${k.toFixed(4)})`;
}

/** Opacity and blur (in em) of a word `age` s after it is said, `left` s before its block goes. */
export function wordAt(age: number, left: number, leave: number, style: TypeStyle): { opacity: number; blur: number } {
  if (age < 0 || left <= 0) return { opacity: 0, blur: 0 };
  const p = 1 - (1 - clamp(age / style.appear_s)) ** 3;
  return { opacity: p * (leave > 0 ? clamp(left / leave) : 1), blur: style.blur_em * (1 - p) };
}

/** How dark the shade is at (x, y), 0..1: [beside or behind the words, past the edge of the picture]. */
export function darkAt(b: TypeBlock, tall: boolean, x: number, y: number): [number, number] {
  if (!b.face) {
    const [bx, by, bw, bh] = b.box;
    const cx = bx + bw / 2;
    if (!tall && Math.abs(cx - 0.5) > 0.08) return [cx > 0.5 ? fall((x - bx + 0.3) / 0.32) : fall((bx + bw + 0.3 - x) / 0.32), 0];
    return [by + bh / 2 < 0.55 ? fall((by + bh + 0.36 - y) / 0.38) : fall((y - by + 0.36) / 0.38), 0];
  }
  const [fx, fy, fw, fh] = b.face;
  const [vx, vy, s] = b.view;
  let beside: number;
  if (tall) {
    const edge = fy - 0.25 * fh;
    beside = fall((edge - y) / clamp(edge + vy * s, 0.08, 0.3));
  } else {
    const far = b.side < 0 ? fx - 0.05 * fw - x : x - fx - 1.05 * fw;
    beside = fall((far + 0.035 - 0.07 * Math.sin(y * Math.PI * 0.9 + 0.25)) / 0.36);
  }
  let past = 0;
  const px = vx + x / s, py = vy + y / s;
  const x0 = vx + fx / s, y0 = vy + fy / s;
  const sides: [number, number, boolean][] = [
    [px, x0, vx < -1e-4], [1 - px, 1 - x0 - fw / s, vx + 1 / s > 1 + 1e-4], [py, y0, vy < -1e-4], [1 - py, 1 - y0 - fh / s, vy + 1 / s > 1 + 1e-4],
  ];
  for (const [gone, room, there] of sides) if (there) past = Math.max(past, fall(1 - gone / Math.min(0.2, Math.max(0.01, room))));
  return [beside, past];
}

const SVG = 'http://www.w3.org/2000/svg';
const GRID = 192; // the shade is soft: a small picture of it, enlarged, is as good as a large one
let families = 0;

/** Draws the shade and the words over a player's stage. */
export function createTypeLayer(stage: HTMLElement): { load(p: PlayType | undefined): void; paint(t: number): void } {
  const doc = stage.ownerDocument;
  let type: PlayType | undefined;
  let urls = '';
  let family = { small: 'serif', big: 'serif' };
  let current: { block: PlacedBlock; shades: HTMLCanvasElement[] } | null = null;
  let words: { block: PlacedBlock; svg: SVGSVGElement; leave: number } | null = null;
  const layer = doc.createElement('div');
  layer.dataset.type = '';
  Object.assign(layer.style, { position: 'absolute', inset: '0', overflow: 'hidden', zIndex: '4500', pointerEvents: 'none' });
  stage.appendChild(layer);

  function fonts(p: PlayType): void {
    const key = JSON.stringify(p.fonts);
    if (key === urls || typeof FontFace !== 'function' || !doc.fonts) return;
    urls = key;
    const n = ++families;
    family = { small: `"Large words ${n}"`, big: `"Large word ${n}"` };
    // until the face is there the words stand in the page's serif, in the same places
    for (const [name, url] of [[family.small, p.fonts.small], [family.big, p.fonts.big]]) {
      const face = new FontFace(name.slice(1, -1), `url(${JSON.stringify(url)})`);
      doc.fonts.add(face);
      face.load().catch(() => doc.fonts.delete(face));
    }
  }

  function shade(block: PlacedBlock, p: PlayType): HTMLCanvasElement[] {
    const tall = p.style.height > p.style.width;
    const w = tall ? Math.round((GRID * p.style.width) / p.style.height) : GRID;
    const h = tall ? GRID : Math.round((GRID * p.style.height) / p.style.width);
    const rgb = [1, 3, 5].map((i) => parseInt(p.style.shade.slice(i, i + 2), 16));
    const pair = [0, 1].map(() => {
      const c = doc.createElement('canvas');
      c.width = w;
      c.height = h;
      Object.assign(c.style, { position: 'absolute', inset: '0', width: '100%', height: '100%' });
      return c;
    });
    const to = pair.map((c) => c.getContext('2d'));
    if (!to[0] || !to[1]) return pair;
    const data = to.map((g) => g!.createImageData(w, h));
    for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) {
      const dark = darkAt(block, tall, (i + 0.5) / w, (j + 0.5) / h);
      data.forEach((d, k) => d.data.set([...rgb, 255 * dark[k] * (k ? 1 : block.dark)], 4 * (j * w + i)));
    }
    to.forEach((g, k) => g!.putImageData(data[k], 0, 0));
    return pair;
  }

  function set(block: PlacedBlock, p: PlayType): { block: PlacedBlock; svg: SVGSVGElement; leave: number } {
    const { width: W, height: H, tracking, ink } = p.style;
    const svg = doc.createElementNS(SVG, 'svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', block.text);
    Object.assign(svg.style, { position: 'absolute', inset: '0', width: '100%', height: '100%' });
    for (const w of block.words) {
      const px = w.size * H;
      const e = svg.appendChild(doc.createElementNS(SVG, 'text'));
      e.setAttribute('x', String(w.x * W));
      e.setAttribute('y', String(w.y * H));
      e.textContent = w.text;
      Object.assign(e.style, { fontFamily: w.level === 'big' ? family.big : family.small, fontSize: `${px}px`, letterSpacing: `${tracking * px}px`, fill: ink, opacity: '0' });
    }
    const last = block.dur - Math.max(...block.words.map((w) => w.d));
    return { block, svg, leave: Math.min(p.style.leave_s, 0.25 * last) };
  }

  return {
    load(p) {
      type = p;
      current = words = null;
      layer.replaceChildren();
      if (p) fonts(p);
    },
    paint(t) {
      const now = type && typeAt(type, t);
      if (current && current.block !== now?.block) {
        for (const c of current.shades) c.remove();
        current = null;
      }
      if (type && now) {
        if (!current) {
          current = { block: now.block, shades: shade(now.block, type) };
          layer.prepend(...current.shades);
        }
        current.shades[0].style.opacity = String(now.shade);
        current.shades[1].style.opacity = String(now.framed);
      }
      const said = type?.blocks.find((b) => t >= b.at && t < b.at + b.dur);
      if (words && words.block !== said) {
        words.svg.remove();
        words = null;
      }
      if (!type || !said) return;
      if (!words) layer.append((words = set(said, type)).svg);
      const { leave } = words;
      said.words.forEach((w, i) => {
        const { opacity, blur } = wordAt(t - said.at - w.d, said.at + said.dur - t, leave, type!.style);
        const e = words!.svg.children[i] as SVGTextElement;
        e.style.opacity = opacity.toFixed(3);
        e.style.filter = blur > 0.002 ? `blur(${(blur * w.size * type!.style.height).toFixed(2)}px)` : '';
      });
    },
  };
}

// ---- editing ----

/** The storyboard entry that holds what a person changed about a block. */
export const typeEntry = (part: string, t: number) => `beats/${part}/type@${Math.round(t * 1000)}`;
const ENTRY = /^beats\/([^/]+)\/type@(\d+)$/;

/** The entries of a part's blocks: [entry, seconds of the first word, what was changed]. */
export function typeEntries(entries: Record<string, unknown>, part: string): [string, number, TypeEdit][] {
  return Object.entries(entries).flatMap(([key, v]) => {
    const m = ENTRY.exec(key);
    const edit = (v as { type?: TypeEdit } | null)?.type;
    return m && m[1] === part && edit ? [[key, Number(m[2]) / 1000, edit] as [string, number, TypeEdit]] : [];
  });
}

/** A block with changes on top of those it has: the entry to write. An `undefined` takes that change back. */
export function changeBlock(entries: Record<string, unknown>, part: string, b: Pick<TypeBlock, 't' | 'n'>, change: TypeEdit): Record<string, unknown> {
  const there = typeEntries(entries, part).find(([, t]) => Math.abs(t - b.t) <= 0.15);
  const next = { words: Math.min(12, b.n), ...there?.[2], ...change };
  if ('text' in change) delete next.lines, delete next.big; // counted in words that are not there any more
  const kept = Object.fromEntries(Object.entries(next).filter(([, v]) => v !== undefined)) as TypeEdit;
  const own = Object.keys(kept).some((k) => k !== 'words');
  return { [there?.[0] ?? typeEntry(part, b.t)]: own ? { type: kept } : undefined };
}

/** The words of a block, line by line. */
export function linesOf(b: Pick<TypeBlock, 'words' | 'lines'>): string[][] {
  let k = 0;
  return b.lines.map((n) => b.words.slice(k, (k += n)).map((w) => w.text));
}
/** The words per line after a break before word `at` is set, or taken away when it is there. */
export function toggleBreak(lines: number[], at: number): number[] {
  const breaks = new Set<number>();
  lines.reduce((sum, n) => (breaks.add(sum + n), sum + n), 0);
  if (!breaks.delete(at)) breaks.add(at);
  const row = [...breaks].sort((a, b) => a - b);
  return row.map((b, i) => b - (row[i - 1] ?? 0));
}
