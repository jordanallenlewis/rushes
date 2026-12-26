// When each caption is on the picture and which of its words is lit: the rules of the captions step
// (src/rushes/stages/captions.py), on the same data. The step writes down what it laid the captions out from (`lay` of
// work/captions.json); a change is laid on that, never on where a caption ended up, so both arrive at the same frames
// after any number of changes. Pure. Every rule names the function it follows, and both sides run the cases of
// tests/fixtures/player_rules.json, which the step itself writes.

export type Word = [number, number, string];
/** What a person asked of a caption: other words, none of it, a start (seconds after its first word), a length. */
export interface CueAsk { text?: string; hide?: boolean; shift?: number; hold?: number }
export interface LayCue {
  src: number | null; to: number | null; w?: [number | null, number | null]; words: Word[];
  /** Words in each row, letters a row may have, words in the accent colour, percent it is squeezed to. */
  rows?: number[]; wrap?: number; marks?: number[]; narrow?: number;
  /** No word of it is coloured: the picture under it has that colour. */
  plain?: boolean;
  ask?: CueAsk;
  /** Its first word starts where a first attempt was cut away: it may not come later. */
  first?: boolean;
}
export interface Reading { min_s: number; max_s: number; max_cps: number; gap_frames: number; fps: number; hold_s: number; chain_s: number; max_late_s: number; flash: number }
export interface Look { max_chars: number; lines: number; case: string; word: boolean; still: boolean; /** `band`, `auto` or `off`: how the step finds where a line stands. */ place?: string; /** The room a line has and the width of each letter, pixels: `letter_widths`. */ wide?: { room: number; each: Record<string, number>; other: number } | null; lit: string | null; mark: string | null; text: string; enter?: { fade: number; tags?: object; rise?: number } }
export interface Large { w0: number; w1: number; f0: number; f1: number }
export interface CaptionLay {
  runtime: number | null; restarts?: number[]; pictures?: number[]; cues: LayCue[]; left: { sid: number; src0: number; src1: number; cues: LayCue[] }[];
  large?: Large[]; /** The edit shows words as large type. */ large_on?: boolean; rules: Reading; look: Look;
}
/** One caption as it is shown: on frames [f0, f1); `tail`: where it goes on over the next picture. */
export interface Shown { cue: LayCue; words: Word[]; f0: number; f1: number; tail?: number; moved: boolean }

/** Python's `round`: a half goes to the even number. */
export function even(x: number): number {
  const down = Math.floor(x);
  return x - down === 0.5 ? down + (down % 2 === 0 ? 0 : 1) : Math.round(x);
}
/** `frame_of` of the captions step: the frame nearest a word's time, half way between two always the earlier one. */
export const frameOf = (t: number, fps: number) => Math.ceil((t - 1e-5) * fps - 0.5) + 0;
/** Python's `round(x, n)`: to the nearest of the number as it is stored, a true half to the even digit. */
const digits = (x: number, n: number) => (Number.isInteger(x * 1048576) && Math.abs((x * 10 ** n) % 1) === 0.5 ? even(x * 10 ** n) / 10 ** n : Number(x.toFixed(n)));
export const ms3 = (x: number) => digits(x, 3);
/** Times are kept to the microsecond: without that, a word on the edge between two frames would fall on either. */
export const us6 = (x: number) => digits(x, 6);
const plain = (s: string) => s.replace(/[^\p{L}\p{N}_']/gu, '').toLowerCase();
const textOf = (c: Word[]) => c.map((w) => w[2]).join(' ');
/** Length as Python counts it. */
const long = (s: string) => [...s].length;

// ---- what a new text leaves of the words ----

/** `pair_words` of src/rushes/caption_edits.py. */
export function pairWords(now: string[], old: string[]): (number | null)[] {
  const [a, b] = [now.map(plain), old.map(plain)];
  const best = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) best[i][j] = a[i] === b[j] ? best[i + 1][j + 1] + 1 : Math.max(best[i + 1][j], best[i][j + 1]);
  const out: (number | null)[] = a.map(() => null);
  for (let i = 0, j = 0; i < a.length && j < b.length; ) {
    if (a[i] === b[j]) out[i++] = j++;
    else if (best[i + 1][j] >= best[i][j + 1]) i++;
    else j++;
  }
  let [at, last] = [-1, -1];
  for (const [k, m] of [...out.flatMap((m, k): [number, number][] => (m === null ? [] : [[k, m]])), [a.length, b.length]]) {
    if (k - at === m - last) for (let n = at + 1; n < k; n++) out[n] = last + n - at;
    [at, last] = [k, m];
  }
  return out;
}
/** `text_left` of src/rushes/caption_edits.py: a text without what it says for the words that went out. */
export function textLeft(text: string, old: string[], gone: Set<number>): string {
  const said = text.split(/\s+/).filter(Boolean);
  const pairs = pairWords(said, old);
  return said
    .filter((_, k) => {
      const m = pairs[k];
      if (m !== null) return !gone.has(m);
      const before = pairs.slice(0, k).filter((p) => p !== null).at(-1) ?? -1;
      const after = pairs.slice(k + 1).find((p) => p !== null) ?? old.length;
      const there = Array.from({ length: Math.max(0, after - before - 1) }, (_, n) => before + 1 + n);
      return !there.length || there.some((n) => !gone.has(n));
    })
    .join(' ');
}
/** The words of a caption with a person's text in them: the end of `apply_overrides`. */
export function withWords(c: Word[], text: string): Word[] {
  const toks = text.split(/\s+/).filter(Boolean);
  if (!toks.length) return c;
  if (toks.length === c.length) return c.map((w, i) => [w[0], w[1], toks[i]]);
  const at: number[] = [];
  let k = 0;
  for (const tok of toks) {
    while (k < c.length && plain(c[k][2]) !== plain(tok)) k++;
    if (k === c.length) break;
    at.push(k++);
  }
  if (at.length === toks.length) return at.map((n, i) => [c[n][0], c[n][1], toks[i]]);
  const [a, b] = [c[0][0], c[c.length - 1][1]];
  const d = (b - a) / toks.length;
  return toks.map((tok, i) => [ms3(a + i * d), i + 1 < toks.length ? ms3(a + (i + 1) * d) : b, tok]);
}

// ---- when a caption is shown ----

/** `put_cues` of the captions step: puts the cues a person moved in place ([cue, first frame, frames]; null keeps what the
 * rules gave). Changes `fs`, says which cues changed. Both also run tests/fixtures/put_cues.json. */
export function putCues(fs: [number, number][], asked: [number, number | null, number | null][], end: number, gap: number, flash: number): number[] {
  const done = new Set<number>();
  const want = new Map([...asked].sort((a, b) => a[0] - b[0]).map(([k, at, n]): [number, [number, number]] => [k, [at ?? fs[k][0], Math.max(flash, n ?? fs[k][1] - fs[k][0])]]));
  // the latest each cue can end, so that all after it still have a flash
  const last = fs.map(([, f1], k) => { const w = want.get(k); return w ? Math.max(f1, w[0] + w[1]) : f1; });
  for (let k = fs.length - 1; k >= 0; k--) last[k] = Math.min(last[k], k + 1 < fs.length ? last[k + 1] - flash - gap : end);
  for (const [k, [at, n]] of want) {
    const lo = k ? fs[k - 1][0] + flash + gap : 0;
    const hi = k + 1 < fs.length ? last[k + 1] - flash - gap : end;
    if (hi - lo < flash) continue;
    const f0 = Math.min(Math.max(at, lo), hi - flash);
    const f1 = Math.min(f0 + n, hi);
    fs[k] = [f0, f1];
    done.add(k);
    if (k && fs[k - 1][1] > f0 - gap) { fs[k - 1] = [fs[k - 1][0], f0 - gap]; done.add(k - 1); }
    if (k + 1 < fs.length && fs[k + 1][0] < f1 + gap) { fs[k + 1] = [f1 + gap, fs[k + 1][1]]; done.add(k + 1); }
  }
  return [...done].sort((a, b) => a - b);
}

const SLIVER_S = 0.35; // PICTURE_SLIVER_S

/** `cue_frames` before a person's times: from the words, their length and what comes next. */
function ruled(chunks: { words: Word[]; first?: boolean }[], r: Reading, runtime: number | null, pictures: number[]): [number, number][] {
  const { fps, gap_frames: g, flash } = r;
  const fr = (t: number) => frameOf(t, fps);
  const minF = Math.ceil(r.min_s * fps - 1e-6);
  const maxF = Math.floor(r.max_s * fps + 1e-6);
  const chain = even(r.chain_s * fps);
  const rt = runtime === null ? null : Math.floor(runtime * fps + 1e-6);
  const floor = rt === null ? flash : Math.min(flash, Math.max(1, rt));
  const delay = (c: { first?: boolean }) => (c.first ? 0 : Math.max(0, Math.floor(r.max_late_s * fps + 1e-6)));
  const fs: [number, number][] = [];
  chunks.forEach((c, i) => {
    const w0 = fr(c.words[0][0]);
    let f0 = w0;
    const p = fs.at(-1);
    if (p) {
      if (p[1] + g > w0 + delay(c)) p[1] = Math.max(p[0] + flash, w0 + delay(c) - g);
      f0 = Math.max(w0, p[1] + g);
    }
    let f1 = Math.max(fr(c.words.at(-1)![1] + r.hold_s), f0 + Math.max(minF, Math.ceil((long(textOf(c.words)) / r.max_cps) * fps - 1e-6)));
    if (i + 1 < chunks.length) {
      const limit = fr(chunks[i + 1].words[0][0]) - g;
      if (limit - f1 < chain) f1 = limit;
    }
    fs.push([f0, Math.max(Math.min(f1, f0 + maxF), f0 + minF)]);
  });
  if (rt !== null) {
    let next = rt + g;
    for (const p of [...fs].reverse()) {
      p[1] = Math.min(p[1], next - g);
      p[0] = Math.max(0, Math.min(p[0], p[1] - floor));
      p[1] = Math.max(p[1], p[0] + 1);
      next = p[0];
    }
  }
  if (pictures.length && r.max_late_s > 0) {
    // `align_to_pictures`: a caption never shows a few frames over the picture before or after its own
    const sliver = Math.floor(SLIVER_S * fps + 1e-6);
    for (const b of pictures.map((t) => even(t * fps))) {
      for (let k = 0; k < fs.length; k++) {
        const p = fs[k];
        if (!(p[0] < b && b < p[1])) continue;
        const [head, tail] = [b - p[0], p[1] - b];
        if (head <= sliver && b <= fr(chunks[k].words[0][0]) + delay(chunks[k]) && tail >= flash) {
          if (k && fs[k - 1][1] >= p[0] - g) fs[k - 1][1] = Math.max(fs[k - 1][1], b - g);
          p[0] = b;
        } else if (tail <= sliver && head >= flash) p[1] = b;
        break;
      }
    }
  }
  return fs;
}

/** Every caption on its frames: `apply_overrides`, `cue_frames` and `picture_tails` of the captions step. */
export function layCaptions(cues: LayCue[], r: Reading, runtime: number | null, pictures: number[]): Shown[] {
  const shown = cues.filter((c) => c.words.length && !c.ask?.hide).map((cue) => ({ cue, first: cue.first, words: cue.ask?.text ? withWords(cue.words, cue.ask.text) : cue.words }));
  if (!shown.length) return [];
  const { fps, gap_frames: gap } = r;
  const fs = ruled(shown, r, runtime, pictures);
  const asked = shown.flatMap(({ cue }, k): [number, number | null, number | null][] => {
    const a = cue.ask;
    if (a?.shift === undefined && a?.hold === undefined) return [];
    return [[k, a.shift === undefined ? null : even((cue.words[0][0] + a.shift) * fps), a.hold === undefined ? null : even(a.hold * fps)]];
  });
  const end = runtime === null ? Math.max(1, ...fs.map((x) => x[1])) + even(r.max_s * fps) : Math.floor(runtime * fps + 1e-6);
  const moved = new Set(asked.length ? putCues(fs, asked, end, gap, r.flash) : []);
  const out = shown.map(({ cue, words }, k): Shown => ({ cue, words, f0: fs[k][0], f1: fs[k][1], moved: moved.has(k) }));
  if (pictures.length) {
    // `picture_tails`: the line goes on over the new picture while its last word is still being said
    const free = ruled(shown, r, runtime, []);
    if (asked.length) putCues(free, asked, end, gap, r.flash);
    const changes = new Set(pictures.map((t) => even(t * fps)));
    out.forEach((s, k) => {
      if (!changes.has(s.f1) || frameOf(s.words.at(-1)![1], fps) <= s.f1 || s.moved) return;
      const to = Math.min(free[k][1], k + 1 < out.length ? out[k + 1].f0 - gap : Infinity);
      if (to > s.f1) s.tail = to;
    });
  }
  return out;
}

// ---- the word that is lit ----

/** `word_steps`: [word, from, to) of a cue that shows one word at a time. */
export function wordSteps(said: [number, number][], f0: number, f1: number): [number, number, number][] {
  const n = said.length;
  const edges = [f0, ...said.slice(1).map(([a]) => Math.min(Math.max(a, f0), f1)), f1];
  for (let i = 1; i < n; i++) edges[i] = Math.min(Math.max(edges[i], edges[i - 1] + 1), n <= f1 - f0 ? f1 - (n - i) : Math.max(f0, f1 - 1));
  return said.map((_, i) => [i, edges[i], edges[i + 1]]);
}
/** `lit_steps`: [word, from, to) of a cue whose spoken word is lit (-1: none), and the words that share a light. */
export function litSteps(said: [number, number][], f0: number, f1: number, moved: boolean): { steps: [number, number, number][]; tied: Map<number, number> } {
  const at = (f: number) => Math.min(Math.max(f, f0), f1);
  const edges = [f0, ...said.slice(1).map(([a]) => at(a)), f1];
  const steps: [number, number, number][] = [];
  const tied = new Map<number, number>();
  let cursor = f0;
  for (let i = 0; i < said.length; i++) {
    if (tied.has(i)) continue;
    const [a, b] = said[i];
    const start = Math.max(cursor, at(a));
    if (start >= f1) break;
    if (moved && i + 1 < said.length && said[i + 1][0] <= f0) continue;
    let j = i + 1;
    while (j < said.length && at(said[j][0]) === start && at(said[j][1]) === start && at(b) === start) tied.set(j++, i);
    const stop = Math.max(start + 1, edges[j]);
    if (cursor < start) steps.push([-1, cursor, start]);
    steps.push([i, start, stop]);
    cursor = stop;
  }
  if (!steps.length && f1 > f0) steps.push([-1, f0, f1]);
  return { steps, tied };
}

const BLOCK = /[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff01-\uff60]/; // Chinese, Japanese, Korean: all one width
/** Whether the width of every letter is known here. */
export const measured = (text: string, wide: Look['wide']) => !wide || [...text.normalize('NFC')].every((c) => c in wide.each || BLOCK.test(c));
/** `squeeze`: how narrow (percent) a line is set to fit the picture; undefined when it fits. */
export function squeezed(text: string, wide: Look['wide']): number | undefined {
  if (!wide) return undefined;
  const width = [...text.normalize('NFC')].reduce((a, c) => a + (wide.each[c] ?? wide.other), 0);
  return width > wide.room ? Math.max(1, Math.floor((100 * wide.room) / width)) : undefined;
}

// ---- its rows ----

/** How many words stand in each row, as `split_lines` has it. With more than one row the step also weighs where a phrase
 * breaks: `sure` is false where only the update can say that. */
export function rowsOf(words: Word[], wrap: number, lines: number): { rows: number[]; sure: boolean } {
  const n = words.length;
  const size = words.map((w) => long(w[2]));
  const width = (i: number, j: number) => size.slice(i, j).reduce((a, b) => a + b, 0) + (j - i - 1);
  if (lines < 2 || width(0, n) <= wrap || n < 2) return { rows: [n], sure: true };
  const fits = (cuts: number[]) => cuts.slice(1).every((c, k) => width(cuts[k], c) <= wrap || c - cuts[k] === 1);
  for (let rows = 2; rows <= n; rows++) {
    const best = new Map<string, [number, number[]]>();
    const less = (a: [number, number[]], b: [number, number[]]) => a[0] - b[0] || a[1].map((x, i) => x - (b[1][i] ?? 0)).find((x) => x) || a[1].length - b[1].length;
    const go = (i: number, k: number): [number, number[]] => {
      const key = `${i},${k}`;
      const old = best.get(key);
      if (old) return old;
      let res: [number, number[]] | null = k === 1 ? [width(i, n), []] : null;
      for (let j = i + 1; k > 1 && j <= n - k + 1; j++) {
        const [w, cuts] = go(j, k - 1);
        const one: [number, number[]] = [Math.max(width(i, j), w), [j, ...cuts]];
        if (!res || less(one, res) < 0) res = one;
      }
      best.set(key, res!);
      return res!;
    };
    const cuts = [0, ...go(0, rows)[1], n];
    if (fits(cuts)) return { rows: cuts.slice(1).map((c, k) => c - cuts[k]), sure: rows > 2 };
  }
  return { rows: [n], sure: false };
}
