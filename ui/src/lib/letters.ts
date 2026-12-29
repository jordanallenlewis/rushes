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
  bord: number; an: number; spacing: number; rtl?: boolean; packed?: boolean;
}
export interface Letters { w: number; h: number; styles: Record<string, LetterStyle>; events: Letter[] }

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
  // Keep the caption layer off the picture while a large font arrives. Drawing a
  // missing-glyph box even for the first frames would misrepresent the export.
  const packed = Object.values(letters.styles).filter(s => s.packed);
  if (packed.length && document.fonts?.load) {
    svg.style.visibility = 'hidden';
    const ready = packed.map(st => document.fonts.load(`${st.bold ? 700 : 400} 20px ${family(st.font)}`));
    void Promise.all(ready).then(() => { svg.style.visibility = ''; }, () => { svg.remove(); });
  }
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
        direction: st.rtl ? 'rtl' : 'ltr',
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
