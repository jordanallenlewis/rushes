import fc from 'fast-check';
import { readFileSync, readdirSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { FIRST_RUN, LATE, Pacer, estimate, minutes, roughView, timeText, type Pace, type PaceInput } from '../../src/lib/pace';
import { emptyRun, reduce, reduceAll } from '../../src/lib/runModel';
import type { Run, RushesEvent } from '../../src/lib/types';

const T0 = 1000;
const ev = (t: number, type: string, stage: string | null = null, more: object = {}, run = 'r1') => ({ schema: 'rushes.event/1', seq: 0, t: T0 + t, run, type, stage, ...more }) as unknown as RushesEvent;
const begin = (stages: string[], more: object = {}, run = 'r1') => ev(0, 'run_start', null, { stages, take: 'k', profile: 'p', outdir: '.', ...more }, run);

/** The run as a page sees it, asked every `every` seconds: the events that came by then, and the clock. */
function watch(events: RushesEvent[], expected: Record<string, number>, over: Partial<PaceInput> & { every?: number; until?: number; from?: number } = {}): (Pace & { t: number })[] {
  const { every = 0.3, from = 0, until = events.at(-1)!.t - events[0].t, ...input } = over;
  const p = new Pacer();
  const out: (Pace & { t: number })[] = [];
  let run = emptyRun();
  let i = 0;
  for (let t = from; t <= until; t += every) {
    const now = events[0].t + t;
    while (i < events.length && events[i].t <= now) run = reduce(run, events[i++]);
    out.push({ t, ...p.read({ key: 'k/p', run, expected, now, paused: false, ...input }) });
  }
  return out;
}
const rises = (list: Pace[]) => list.every((x, i) => i === 0 || (x.progress ?? 0) >= (list[i - 1].progress ?? 0));
const at = (list: (Pace & { t: number })[], t: number) => list.filter((x) => x.t <= t).at(-1)!;

const folder = 'mock/fixtures/root/sample-take/_rushes/talking-head';
const recorded = readFileSync(`${folder}/mock/sim-events.ndjson`, 'utf8').trim().split('\n').map((l) => JSON.parse(l) as RushesEvent);
const state = JSON.parse(readFileSync(`${folder}/state.json`, 'utf8')) as { stages: Record<string, { secs: number }> };
const lastSecs = Object.fromEntries(Object.entries(state.stages).map(([k, v]) => [k, v.secs]));

describe('a recorded run', () => {
  it('always says a time, never goes back and never stands still', () => {
    const seen = watch(recorded, lastSecs).slice(0, -1);
    expect(seen.filter((x) => !x.text)).toEqual([]);
    expect(rises(seen)).toBe(true);
    for (const x of seen) if (x.t >= 3) expect(x.progress! - at(seen, x.t - 3).progress!, `at ${x.t}`).toBeGreaterThan(0.005);
  });
  it('says the same on a page that is opened in the middle of it', () => {
    const all = watch(recorded, lastSecs);
    for (let from = 0.6; from < 58; from += 1.5) expect(Math.abs(watch(recorded, lastSecs, { from, until: from })[0].progress! - at(all, from + 0.01).progress!), `at ${from}`).toBeLessThan(0.02);
  });
  it('is on time when every step takes what it took last time', () => {
    const same = Object.fromEntries(recorded.flatMap((e) => { const s = e.type === 'start' && recorded.find((d) => d.type === 'done' && d.stage === e.stage); return s ? [[e.stage as string, s.t - e.t]] : []; }));
    const total = recorded.at(-1)!.t - recorded[0].t;
    for (const x of watch(recorded, same).slice(0, -1)) {
      expect(Math.abs(x.progress! - x.t / total), `at ${x.t}`).toBeLessThan(0.06);
      expect(Math.abs(x.left! - (total - x.t))).toBeLessThan(4);
    }
  });
});

it('a first run of which the early steps were quick is not far already', () => {
  const total = recorded.at(-1)!.t - recorded[0].t;
  const seen = watch(recorded, {}).slice(0, -1);
  expect(rises(seen)).toBe(true);
  for (const x of seen) expect(x.progress! - x.t / total, `at ${x.t}`).toBeLessThan(0.25);
});

describe('the time', () => {
  const stages = ['cut', 'matte', 'render'];
  const usual = { cut: 60, matte: 300, render: 240 };
  it('is there from the first second and between two steps, from what a step took last time', () => {
    const events = [begin(stages), ev(1, 'start', 'cut'), ev(61, 'done', 'cut', { secs: 60, cache: 'miss' }), ev(61, 'start', 'matte'), ev(100, 'device', 'matte', { backend: 'cpu' })];
    const seen = watch(events, usual, { every: 1 });
    expect(seen[0].text).toBe('about 10 min left');
    expect(at(seen, 62).text).toBe('about 9 min left');
    expect(at(seen, 100).left).toBeCloseTo(300 - 39 + 240, 0);
  });
  it('counts steps that work side by side once', () => {
    const run = reduceAll([begin(stages, { mode: 'dag', deps: { cut: [], matte: [], render: ['cut', 'matte'] } }), ev(1, 'start', 'cut'), ev(1, 'start', 'matte')]);
    expect(estimate(run, usual, T0 + 1).left).toBe(540);
  });
  it('counts steps from the cache as done at once', () => {
    const run = reduceAll([begin(stages), ev(0.1, 'done', 'cut', { secs: 0, cache: 'hit' }), ev(0.2, 'done', 'matte', { secs: 0, cache: 'hit' }), ev(0.2, 'start', 'render')]);
    const got = new Pacer().read({ key: 'a', run, expected: usual, now: T0 + 0.2, paused: false });
    expect(got.progress).toBeCloseTo(0.6, 2);
    expect(got.text).toBe('about 4 min left');
  });
  it('says nothing while paused, and goes on where it was', () => {
    const run = reduceAll([begin(stages), ev(0, 'start', 'cut')]);
    for (const pauses of [undefined, [[T0 + 30, null]] as [number, null][]]) {
      const p = new Pacer();
      const ask = (now: number, paused: boolean, ends?: number) => p.read({ key: 'a', run, expected: usual, now: T0 + now, paused, pauses: pauses && (ends ? [[T0 + 30, T0 + ends]] : pauses) });
      const before = ask(30, false, 30);
      expect(ask(30, true)).toEqual({ progress: before.progress, left: null, text: '' });
      expect(ask(3000, true)).toEqual({ progress: before.progress, left: null, text: '' });
      const after = ask(3000, false, 3000);
      expect(after.progress).toBeCloseTo(before.progress!, 5);
      expect(after.text).toBe(before.text);
    }
  });
  it('takes a pause out of what a step says itself', () => {
    // 30 s of work and 90 s of pause, half done: the step believes that it needs 120 s more
    const run = reduceAll([begin(['cut']), ev(0, 'start', 'cut'), ev(120, 'progress', 'cut', { fraction: 0.5, eta_s: 120 })]);
    expect(estimate(run, {}, T0 + 120, [[T0 + 10, T0 + 100]]).left).toBeCloseTo(30, 5);
  });
  it('says when a run is late, and the bar still moves', () => {
    const run = reduceAll([begin(['render']), ev(0, 'start', 'render')]);
    const p = new Pacer();
    const seen = [100, 235, 239, 270, 400, 900, 5000].map((t) => p.read({ key: 'a', run, expected: usual, now: T0 + t, paused: false }));
    expect(seen.map((x) => x.text)).toEqual(['about 2 min left', 'under 1 min left', 'under 1 min left', LATE, LATE, LATE, LATE]);
    expect(seen[3].progress!).toBeGreaterThan(seen[2].progress!);
    expect(seen.at(-1)!.progress).toBeLessThan(1);
  });
  it('says that a step without end is late though others wait behind it', () => {
    const run = reduceAll([begin(stages), ev(0, 'start', 'cut')]);
    const text = (t: number) => new Pacer().read({ key: 'a', run, expected: usual, now: T0 + t, paused: false }).text;
    expect(text(70)).toBe('about 9 min left');
    expect(text(1000)).toBe(LATE);
  });
  it('on a first run comes after a few steps, and then stays', () => {
    const more = ['ingest', 'analyze', 'transcribe', 'cut', 'matte', 'render'];
    const events = [begin(more), ...more.slice(0, 4).flatMap((s, i) => [ev(i * 20, 'start', s), ev(i * 20 + 20, 'done', s, { secs: 20, cache: 'miss' })]), ev(80, 'start', 'matte'), ev(90, 'progress', 'matte', { fraction: 0.1, eta_s: 90 }), ev(180, 'done', 'matte', { secs: 100, cache: 'miss' }), ev(180, 'start', 'render'), ev(200, 'device', 'render', { backend: 'cpu' })];
    const seen = watch(events, {}, { every: 1 });
    expect(at(seen, 0).text).toBe(FIRST_RUN);
    expect(at(seen, 85).text).toBe(FIRST_RUN);
    expect(at(seen, 90).text).toMatch(/^about \d+ min left$/);
    expect(seen.filter((x) => x.t >= 90 && !/min left|longer/.test(x.text))).toEqual([]);
    expect(rises(seen)).toBe(true);
  });
  it('has the wanted words', () => {
    expect([12, 3, 1, 0, 60, 85].map(timeText)).toEqual(['about 12 min left', 'about 3 min left', 'about 1 min left', 'under 1 min left', 'about 1 h left', 'about 1 h 25 min left']);
  });
  it('does not go to and fro between two values', () => {
    let shown = minutes(150, null);
    let changes = 0;
    for (let i = 0; i < 50; i++) {
      const next = minutes(150 + (i % 2 ? 12 : -12), shown);
      if (next !== shown) changes++;
      shown = next;
    }
    expect(changes).toBeLessThanOrEqual(1);
    expect(minutes(65, 0)).toBe(0);
    expect(minutes(55, 1)).toBe(1);
    expect(minutes(50, 1)).toBe(0);
    expect(minutes(600, 3)).toBe(10);
  });
});

describe('one run, one answer', () => {
  const run = reduceAll([begin(['cut', 'render']), ev(0, 'start', 'cut')]);
  const input = { key: 'a', run, expected: { cut: 10, render: 10 }, now: T0 + 5, paused: false };
  it('keeps the expectation it began with, whatever the build writes over it', () => {
    const p = new Pacer();
    p.read(input);
    expect(p.read({ ...input, expected: { cut: 5, render: 9000 } }).progress).toBeCloseTo(0.25, 5);
  });
  it('starts over with a new run, and says nothing before it has spoken', () => {
    const p = new Pacer();
    expect(p.read({ ...input, now: T0 + 9 }).progress).toBeCloseTo(0.45, 2);
    expect(p.read({ ...input, starting: true })).toEqual({ progress: null, left: null, text: '' });
    expect(p.read({ ...input, expected: null }).text).toBe('');
    const next = reduceAll([begin(['cut', 'render'], {}, 'r2')]);
    expect(p.read({ ...input, run: next, now: T0 }).progress).toBe(0);
  });
  it('is not thrown back while a stream is read again from its start', () => {
    const p = new Pacer();
    const far = reduce(run, ev(10, 'done', 'cut', { secs: 10, cache: 'miss' }));
    const had = p.read({ ...input, run: far, now: T0 + 11 });
    expect(p.read({ ...input, run: reduceAll([begin(['cut', 'render'])]), now: T0 + 12 })).toEqual(had);
  });
  it('is whole only when the run has ended well', () => {
    const p = new Pacer();
    p.read(input);
    expect(p.read({ ...input, run: reduce(run, ev(20, 'run_end', null, { ok: true, failed: null })) })).toEqual({ progress: 1, left: null, text: '' });
    expect(p.read({ ...input, run: reduce(run, ev(20, 'run_end', null, { ok: false, failed: 'cut' })) }).progress).toBeCloseTo(0.25, 5);
  });
  it('without the events goes by the last one and the time each step takes, not by the count of steps', () => {
    const r = { run_id: 'x', state: 'running', take: 'k', profile: 'p', started: T0, events_run: 'r1', last_event: ev(101, 'progress', 'render', { eta_s: 300 }) } as Run;
    const rough = roughView(r, { render: 300, cut: 60, matte: 40 })!;
    expect(rough.order).toEqual(['cut', 'matte', 'render']);
    const got = new Pacer().read({ ...input, run: rough, expected: { render: 300, cut: 60, matte: 40 }, now: T0 + 101 });
    expect(got.progress).toBeGreaterThan(0.2);
    expect(got.progress).toBeLessThan(0.3);
    expect(got.text).toBe('about 5 min left');
    expect(roughView(r, {})).toBeNull();
  });
});

describe('any run', () => {
  const secs = fc.double({ min: 0, max: 900, noNaN: true });
  const step = fc.record({ took: secs, usual: fc.option(secs), way: fc.constantFrom('hit', 'quiet', 'says'), wrong: fc.double({ min: 0, max: 4, noNaN: true }), after: fc.integer({ min: 0, max: 3 }) });
  it('never goes back, always says something, and stays below the end', () => {
    fc.assert(fc.property(fc.array(step, { minLength: 1, maxLength: 9 }), fc.boolean(), (steps, beside) => {
      const names = steps.map((_, i) => `s${i}`);
      const deps = Object.fromEntries(steps.map((s, i) => [`s${i}`, i > s.after ? [`s${i - s.after - 1}`] : []]));
      const ends: number[] = [];
      const events: RushesEvent[] = [];
      steps.forEach((s, i) => {
        const from = beside ? (i > s.after ? ends[i - s.after - 1] : 0) : (ends[i - 1] ?? 0);
        const took = s.way === 'hit' ? 0 : s.took;
        ends.push(from + took);
        events.push(ev(from, 'start', names[i]));
        if (s.way === 'says') for (const f of [0.1, 0.4, 0.8]) events.push(ev(from + took * f, 'progress', names[i], { fraction: f, eta_s: took * (1 - f) * s.wrong }));
        events.push(ev(from + took, 'done', names[i], { secs: took, cache: s.way === 'hit' ? 'hit' : 'miss' }));
      });
      const all = [begin(names, beside ? { mode: 'dag', deps } : {}), ...events.map((e, i) => ({ e, i })).sort((a, b) => a.e.t - b.e.t || a.i - b.i).map((x) => x.e)];
      const expected = Object.fromEntries(steps.flatMap((s, i) => (s.usual === null ? [] : [[names[i], s.usual]])));
      const until = Math.max(...ends) + 1;
      const seen = watch(all, expected, { every: until / 40, until });
      expect(rises(seen)).toBe(true);
      for (const x of seen) {
        expect(x.text).not.toBe('');
        expect(x.progress).toBeGreaterThanOrEqual(0);
        expect(x.progress).toBeLessThan(1);
        if (x.left !== null) expect(Number.isFinite(x.left) && x.left >= 0).toBe(true);
      }
    }), { numRuns: 300 });
  });
});

it('no page works out the time or the progress for itself', () => {
  const files = readdirSync('src', { recursive: true, encoding: 'utf8' }).filter((f) => /\.(ts|svelte)$/.test(f));
  const asks = files.filter((f) => /\b(runEta|overallProgress|statusProgress)\b/.test(readFileSync(`src/${f}`, 'utf8').replace(/^\s*(\/\/|\*|\/\*).*$/gm, '')));
  expect(asks.filter((f) => !/lib\/runModel\.ts$/.test(f))).toEqual([]);
});

it('never increases the time shown when a step revises its estimate', () => {
  const seen = watch([begin(['render', 'qa']), ev(0, 'start', 'render'),
    ...Array.from({ length: 20 }, (_, i) => ev(i + 1, 'progress', 'render', { eta_s: 100 + 130 * i, fraction: 0.1 }))],
    { render: 100, qa: 10 }, { every: 1 });
  expect(new Set(seen.map((x) => x.text))).toEqual(new Set(['about 2 min left']));
  expect(seen.every((x) => x.left! <= 110)).toBe(true);
});
