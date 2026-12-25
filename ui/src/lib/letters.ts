// The captions of the planned edit, drawn as the finished film burns them in: `work/captions.ass`, which the server
// sends as drawing instructions (src/rushes/serve/live_plan.py), as SVG text on the film's own pixel grid.
//
// Invariants:
// - A cue is on screen on the frames libass shows it: the frame's time in whole milliseconds, t0 <= time < t1.
// - A line's size and baseline follow the font's own ascent and descent, which is how libass measures a Fontsize.

export interface Tags {
  pos?: [number, number]; move?: number[]; fad?: [number, number]; an?: number; p?: number; blur?: number; fs?: number;
  fscx?: number; fscy?: number; bord?: number; shad?: number; b?: number; fill?: string | null; line?: string | null;
  fill_a?: number; line_a?: number; wait_a?: number; all_a?: number;
  t?: { ms: [number, number] | null; accel: number; to: Tags }[];
}
export interface Span { text: string; tags?: Tags }
export interface Letter { t0: number; t1: number; layer: number; style: string; spans: Span[] }
export interface LetterStyle {
  font: string; metrics: [number, number, number]; size: number; bold: boolean; fill: string; fill_a: number; line: string; line_a: number;
  bord: number; an: number; spacing: number;
}
export interface Letters {
  w: number; h: number; styles: Record<string, LetterStyle>; events: Letter[];
  /** Frames between two cues, and the fewest a cue is shown. */
  gap?: number; flash?: number;
}

/** The time libass is asked with for frame `f`. */
export const frameMs = (f: number, fps: number) => Math.floor((f * 1000) / fps + 1e-6);
export const onFrame = (e: Pick<Letter, 't0' | 't1'>, ms: number) => Math.round(e.t0 * 1000) <= ms && ms < Math.round(e.t1 * 1000);

/** Font size in CSS pixels and where the baseline of the last line is, for a Fontsize in the film's pixels. */
export function measure(size: number, [em, up, down]: [number, number, number]): { px: number; down: number } {
  return { px: (size * em) / (up + down), down: (size * down) / (up + down) };
}

const words = (spans: Span[]) => spans.filter((s) => s.text.trim());
const allTags = (spans: Span[]): Tags => Object.assign({}, ...spans.map((s) => s.tags ?? {}));

/** The cue's events with other words in it, lit one after the other over the same time, as an edited caption is. */
export function retext(events: Letter[], t0: number, t1: number, text: string): Letter[] {
  const said = text.trim().split(/\s+/).filter(Boolean);
  return events.map((e) => {
    const mid = (e.t0 + e.t1) / 2;
    if (mid < t0 || mid >= t1 || e.spans.some((s) => s.tags?.p) || !said.length) return e;
    const first = e.spans.find((s) => s.tags)?.tags ?? {};
    const old = words(e.spans);
    const lit = [...old].reverse().find((s) => s.tags?.fill && !/^#ffffff$/i.test(s.tags.fill));
    const colour = lit?.tags?.fill;
    const at = colour ? Math.min(said.length - 1, Math.floor(((mid - t0) / Math.max(1e-6, t1 - t0)) * said.length)) : -1;
    const spans: Span[] = [{ text: '', tags: { ...first, fill: undefined } }];
    said.forEach((word, i) => {
      if (i) spans.push({ text: ' ' });
      spans.push({ text: word, tags: { fill: i === at ? colour : null } });
    });
    return { ...e, spans };
  });
}

/** Puts the cues a person moved in place ([cue, first frame, frames]; null keeps what it had), as the captions step does:
 * `put_cues` of src/rushes/stages/captions.py. Both run the cases of tests/fixtures/put_cues.json. Changes `fs` and says
 * which cues changed. */
export function putCues(fs: [number, number][], asked: [number, number | null, number | null][], end: number, gap: number, flash: number): number[] {
  const done = new Set<number>();
  for (const [k, at, long] of [...asked].sort((a, b) => a[0] - b[0])) {
    const lo = k ? fs[k - 1][0] + flash + gap : 0;
    const hi = k + 1 < fs.length ? fs[k + 1][1] - flash - gap : end;
    if (hi - lo < flash) continue;
    const n = Math.max(flash, long ?? fs[k][1] - fs[k][0]);
    const f0 = Math.min(Math.max(at ?? fs[k][0], lo), hi - flash);
    const f1 = Math.min(f0 + n, hi);
    fs[k] = [f0, f1];
    done.add(k);
    if (k && fs[k - 1][1] > f0 - gap) { fs[k - 1] = [fs[k - 1][0], f0 - gap]; done.add(k - 1); }
    if (k + 1 < fs.length && fs[k + 1][0] < f1 + gap) { fs[k + 1] = [f1 + gap, fs[k + 1][1]]; done.add(k + 1); }
  }
  return [...done].sort((a, b) => a - b);
}

/** The first frame an event of the captions file is on: its times lie a little before the frame. */
export const frameAt = (t: number, fps: number) => Math.ceil(t * fps - 0.05);

/** A cue's events on other frames: the line comes and goes with [f0, f1), and the lit word still follows the voice. */
export function putEvents(events: Letter[], from: [number, number], to: [number, number], fps: number): Letter[] {
  const inside = (e: Letter) => { const mid = (frameAt(e.t0, fps) + frameAt(e.t1, fps)) / 2; return mid >= from[0] && mid < from[1]; };
  const at = (f: number) => (f - 0.2) / fps;
  const [t0, t1] = [at(to[0]), at(to[1])];
  const own = events.filter((e) => inside(e) && !e.spans.some((s) => s.tags?.p)).sort((a, b) => a.t0 - b.t0);
  const plates = events.filter((e) => inside(e) && e.spans.some((s) => s.tags?.p)).map((e) => ({ ...e, t0, t1 }));
  if (!own.length) return plates.length ? [...events.filter((e) => !inside(e)), ...plates] : events;
  const head = (e: Letter) => e.spans[0]?.tags ?? {};
  const first = own[0];
  /** `e` with the way in of the cue, or without one. */
  const opens = (e: Letter, on: boolean): Letter => {
    const { move, fad: _f, t: _t, ...rest } = head(e);
    const still: Tags = { ...rest, pos: rest.pos ?? (move ? [move[2], move[3]] : undefined) };
    const [lead, ...others] = e.spans;
    return { ...e, spans: [{ ...lead, tags: on ? { ...head(first), fill: head(e).fill } : still }, ...others] };
  };
  let put = own.map((e, i) => ({ ...e, t0: Math.max(e.t0, t0), t1: i === own.length - 1 ? t1 : Math.min(e.t1, t1) })).filter((e) => e.t1 - e.t0 > 0.5 / fps);
  if (!put.length) put = [{ ...own[own.length - 1], t0, t1 }];
  if (put[0].t0 - t0 > 0.5 / fps) {
    if (own.length === 1) put[0].t0 = t0;
    else {
      const lit = first.spans.findIndex((s) => s.text.trim() && s.tags?.fill);
      const dark = first.spans.map((s, i) => (i === lit ? { ...s, tags: { ...s.tags, fill: own[1].spans[i]?.tags?.fill ?? null } } : s));
      put = [{ ...first, spans: dark, t0, t1: put[0].t0 }, ...put];
    }
  }
  return [...events.filter((e) => !inside(e)), ...plates, ...put.map((e, i) => (own.length === 1 ? e : opens(e, i === 0)))];
}

const NS = 'http://www.w3.org/2000/svg';
const make = <K extends keyof SVGElementTagNameMap>(name: K, to: Record<string, string | number>, parent?: Element): SVGElementTagNameMap[K] => {
  const e = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(to)) e.setAttribute(k, String(v));
  parent?.appendChild(e);
  return e;
};
const mix = (a: number, b: number, k: number) => a + (b - a) * k;

export function mountLetters(stage: HTMLElement, letters: Letters, fps: number, family: (font: string) => string) {
  const svg = make('svg', { viewBox: `0 0 ${letters.w} ${letters.h}`, 'aria-hidden': 'true', preserveAspectRatio: 'none' });
  Object.assign(svg.style, { position: 'absolute', inset: '0', width: '100%', height: '100%', zIndex: '3500', pointerEvents: 'none' });
  svg.dataset.letters = '';
  stage.appendChild(svg);
  const shown = new Map<Letter, SVGGElement>();
  const ordered = [...letters.events].sort((a, b) => a.layer - b.layer || a.t0 - b.t0);

  function build(e: Letter): SVGGElement {
    const st = letters.styles[e.style];
    const g = make('g', {});
    const tags = allTags(e.spans.slice(0, 1));
    const bord = tags.bord ?? st.bord;
    if (tags.p) {
      const drawing = e.spans.map((s) => s.text).join(' ').trim().replace(/\b[mnlbs]\b/g, (c) => ({ m: 'M', n: 'M', l: 'L', b: 'C', s: 'C' })[c] ?? c);
      make('path', { d: `${drawing} Z`, fill: tags.fill ?? st.fill, 'fill-opacity': tags.fill_a ?? st.fill_a }, g);
      return g;
    }
    const size = tags.fs ?? st.size;
    const { px, down } = measure(size, st.metrics);
    const rows: Span[][] = [[]];
    let now: Tags = {};
    for (const s of e.spans) {
      now = { ...now, ...s.tags };
      s.text.split(/\\N/).forEach((part, i) => {
        if (i) rows.push([]);
        if (part) rows.at(-1)!.push({ text: part.replace(/\\h/g, '\u00a0'), tags: { ...now } });
      });
    }
    const an = tags.an ?? st.an;
    const up = an <= 3 ? 0 : an <= 6 ? 0.5 : 1; // where the block stands: on its point, around it, under it
    rows.forEach((row, i) => {
      const y = -down + (up * rows.length - (rows.length - 1 - i)) * size;
      const text = make('text', {
        x: 0, y, 'text-anchor': an % 3 === 1 ? 'start' : an % 3 === 0 ? 'end' : 'middle', 'font-size': px, 'xml:space': 'preserve',
        'stroke-width': 2 * bord, stroke: tags.line ?? st.line, 'stroke-opacity': tags.line_a ?? st.line_a, 'stroke-linejoin': 'round', 'paint-order': 'stroke',
      }, g);
      Object.assign(text.style, { fontFamily: family(st.font), fontWeight: st.bold ? '700' : '400', letterSpacing: st.spacing ? `${st.spacing}px` : '0', whiteSpace: 'pre' });
      if (!bord) text.setAttribute('stroke', 'none');
      for (const s of row) {
        const span = make('tspan', { fill: s.tags?.fill ?? st.fill, 'fill-opacity': s.tags?.fill_a ?? s.tags?.all_a ?? st.fill_a }, text);
        span.textContent = s.text;
      }
    });
    if (tags.blur) g.style.filter = `blur(${tags.blur}px)`;
    return g;
  }

  function pose(e: Letter, g: SVGGElement, ms: number): void {
    const tags = allTags(e.spans.slice(0, 1));
    const from = ms - e.t0 * 1000;
    const long = (e.t1 - e.t0) * 1000;
    let [x, y] = tags.pos ?? [letters.w / 2, letters.h];
    if (tags.move) {
      const [x0, y0, x1, y1, a = 0, b = long] = tags.move;
      const k = Math.min(1, Math.max(0, (from - a) / Math.max(1, b - a)));
      [x, y] = [mix(x0, x1, k), mix(y0, y1, k)];
    }
    let [sx, sy] = [tags.fscx ?? 100, tags.fscy ?? 100];
    let blur = tags.blur ?? 0;
    for (const t of tags.t ?? []) {
      const [a, b] = t.ms ?? [0, long];
      const k = Math.min(1, Math.max(0, (from - a) / Math.max(1, b - a))) ** t.accel;
      if (t.to.fscx !== undefined) sx = mix(sx, t.to.fscx, k);
      if (t.to.fscy !== undefined) sy = mix(sy, t.to.fscy, k);
      if (t.to.blur !== undefined) blur = mix(blur, t.to.blur, k);
    }
    let opacity = 1;
    if (tags.fad) {
      const [a, b] = tags.fad;
      opacity = Math.max(0, Math.min(1, a ? from / a : 1, b ? (long - from) / b : 1));
    }
    g.setAttribute('transform', `translate(${x} ${y}) scale(${sx / 100} ${sy / 100})`);
    g.setAttribute('opacity', String(opacity));
    if (blur || tags.blur) g.style.filter = `blur(${blur}px)`;
  }

  return {
    draw(t: number): void {
      const ms = frameMs(Math.round(t * fps), fps);
      const on = ordered.filter((e) => onFrame(e, ms));
      for (const [e, g] of shown) if (!on.includes(e)) { g.remove(); shown.delete(e); }
      for (const e of on) {
        let g = shown.get(e);
        if (!g) shown.set(e, (g = svg.appendChild(build(e))));
        pose(e, g, ms);
      }
    },
    destroy: () => svg.remove(),
  };
}
