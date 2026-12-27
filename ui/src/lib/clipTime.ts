// Which part of a clip fits what is said over it: the same sum as src/rushes/clip_time.py, so that a picture added or
// moved on the page shows the right years at once. tests/data/clip-time.json holds the examples both must agree on.

/** The years a clip runs through: [share of the clip, year], both rising. */
export type Run = [number, number][];
/** A time that is named: when it is said, where its sentence starts and ends, the first and the last year it means. */
export type Mark = [number, number, number, number, number];
/** What decides which part shows; only what is known of the clip. `layout`: what the style says about the speaker. */
export interface ClipFit { run?: Run; /** The years were read in its picture. */ read?: boolean; at_s?: number; window?: 'start' | 'end'; cumulative?: boolean; layout?: Layout }
export type Layout = 'screen+cam' | 'screen';

const NOW = 9999, BEFORE_S = 0.5, SENTENCE_S = 10, NEAR_Y = 30;
const r2 = (x: number) => Math.round(x * 100) / 100;

/** The times that count for a picture shown from t0 to t1: those said while it shows, else those of its sentence. */
export function heard(marks: Mark[], t0: number, t1: number): [number, number][] {
  const all = marks.filter((m) => t0 - BEFORE_S <= m[0] && m[0] < t1);
  // "In 1950 it was cool. Today it is hot.": the year was there first, and a word about now in a later sentence leaves it
  const during = all.filter((m) => m[4] < NOW - 1000 || !all.some((x) => x[4] < NOW - 1000 && x[1] < m[1]));
  const near = marks.filter((m) => m[1] - BEFORE_S <= t0 && t0 <= m[2] + 0.05 && Math.abs(m[0] - t0) <= SENTENCE_S);
  return (during.length ? during : near).map((m) => [m[3], m[4]]);
}
function meant(run: Run, named: [number, number][]): [number, number] | null {
  const y0 = run[0][1], y1 = run[run.length - 1][1];
  const out: [number, number][] = [];
  // now counts beside a year only where it is said last: "from 1950 to today", but not "unlike today, in 1950"
  if (named.length && named[named.length - 1][1] !== NOW) named = named.filter((m) => m[1] !== NOW);
  for (const mark of named) {
    const [a, b] = mark.map((y) => (y > NOW - 1000 ? y1 - (NOW - y) : y));
    if (b < y0 - NEAR_Y) continue; // later than its last year: its end is the nearest there is
    out.push([Math.min(Math.max(a, y0), y1), Math.min(Math.max(b, y0), y1)]);
  }
  return out.length ? [Math.min(...out.map((x) => x[0])), Math.max(...out.map((x) => x[1]))] : null;
}
function shareAt(run: Run, year: number): number {
  if (year <= run[0][1]) return run[0][0];
  if (year >= run[run.length - 1][1]) return run[run.length - 1][0];
  for (let i = 1; i < run.length; i++) {
    const [s0, y0] = run[i - 1], [s1, y1] = run[i];
    if (year <= y1) return s0 + ((s1 - s0) * (year - y0)) / Math.max(1e-9, y1 - y0);
  }
  return run[run.length - 1][0];
}
/** The year on screen at this share of the clip. */
export function yearAt(run: Run, share: number): number {
  const at = Math.min(1, Math.max(0, share));
  for (let i = 1; i < run.length; i++) {
    const [s0, y0] = run[i - 1], [s1, y1] = run[i];
    if (at <= s1) return Math.floor(y0 + ((y1 - y0) * (at - s0)) / Math.max(1e-9, s1 - s0) + 1e-6);
  }
  return run[run.length - 1][1];
}
/** What one of several inserts of a file says about it: which words it belongs to, in small letters. */
export interface InsertFit { insert: string; phrases: string[][]; fit: ClipFit }
const plain = (word: string) => word.toLowerCase().replaceAll('ß', 'ss').replace(/[^\p{L}\p{M}\p{N}_']+/gu, '').replace(/^'+|'+$/g, '');
/** The insert whose phrase is said in `words`, from their beginning (`insert_said` in src/rushes/broll.py). */
export function insertSaid(rows: InsertFit[], words: string): InsertFit | undefined {
  const said = words.split(/\s+/).filter(Boolean).map(plain);
  return rows.find((r) => r.phrases.some((p) => p.length > 0 && said.length >= p.length
    && p.every((t, i) => (i < p.length - 1 ? said[i] === t : said[i].startsWith(t)))));
}
/** What the style says about one picture, by its insert and the word it starts on; the same rule as the build
 *  (`fit_of` in src/rushes/storyboard/in_time.py). tests/data/clip-inserts.json holds the examples both must agree on. */
export function fitOf(clip: { fit?: ClipFit; fits?: InsertFit[] } | undefined, word = '', insert = ''): ClipFit {
  const rows = clip?.fits ?? [];
  return (rows.find((r) => r.insert === insert) ?? insertSaid(rows, word))?.fit ?? clip?.fit ?? {};
}
/** The second the clip starts at so that the part of `shown` seconds fits; null: nothing says which part. */
export function fit(seconds: number, shown: number, clip: ClipFit, named: [number, number][]): number | null {
  const last = Math.max(0, seconds - shown);
  if (clip.at_s !== undefined && clip.at_s >= 0) return r2(Math.min(clip.at_s, last));
  if (clip.window === 'start') return 0;
  const years = clip.run?.length ? meant(clip.run, named) : null;
  if (years && clip.run) {
    const run = clip.run;
    let share = shareAt(run, years[1]);
    if (run.length === 2) {
      const middle = (years[1] - run[0][1] + 0.5) / (run[1][1] - run[0][1] + 1);
      share = Math.max(share, middle);
    }
    return r2(Math.min(last, Math.max(0, Math.ceil((seconds * share - shown) * 100 - 1e-6) / 100)));
  }
  return clip.window === 'end' || clip.cumulative ? r2(last) : null;
}
