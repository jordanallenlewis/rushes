import { describe, expect, it } from 'vitest';
import { reduceAll, RunClock } from '../../src/lib/runModel';
import type { RunView } from '../../src/lib/runModel';
import { phaseShares, phases } from '../../src/lib/runState';
import { KEEP_FINISHED_S, taskRows, taskTime } from '../../src/lib/tasks.svelte';
import type { Run, Take } from '../../src/lib/types';

let seq = 0;
const event = (type: string, stage: string | null, extra: Record<string, unknown> = {}) => ({
  schema: 'rushes.event/1', seq: seq++, t: 1000 + seq, run: 'r1', type, stage, ...extra,
});
const fold = (events: unknown[]): RunView => reduceAll(events as never);
const STAGES = ['ingest', 'picture', 'render', 'qa'];
const started = () => event('run_start', null, { stages: STAGES, take: 'take', outdir: 'out', profile: 'talking-head' });

describe('phase rail', () => {
  it('gives each phase the share of the rail its expected time is of the whole', () => {
    const view = fold([started()]);
    const ps = phases(view, { ingest: 10, picture: 60, render: 20, qa: 10 });
    expect(ps.map((p) => p.expected)).toEqual([10, 60, 20, 10]);
    const shares = phaseShares(ps);
    [0.1, 0.6, 0.2, 0.1].forEach((want, i) => expect(shares[i]).toBeCloseTo(want, 5));
  });
  it('counts a step never timed as an average one, and keeps a short phase wide enough for its name', () => {
    const view = fold([started()]);
    expect(phases(view, { picture: 30 }).map((p) => p.expected)).toEqual([30, 30, 30, 30]);
    const shares = phaseShares(phases(view, { ingest: 1, picture: 500, render: 1, qa: 498 }));
    expect(Math.min(...shares)).toBeGreaterThan(0.06);
    expect(shares.reduce((a, b) => a + b, 0)).toBeCloseTo(1, 6);
  });
  it('moves by time, not by the count of steps, and says how long a finished phase took', () => {
    const view = fold([
      started(),
      event('start', 'ingest', { index: 0, of: 4 }), event('done', 'ingest', { secs: 12, cache: 'miss' }),
      event('start', 'picture', { index: 1, of: 4 }), event('progress', 'picture', { fraction: 0.25 }),
    ]);
    const [cut, look, pack] = phases(view, { ingest: 10, picture: 60, render: 20, qa: 10 });
    expect(cut).toMatchObject({ state: 'done', progress: 1, secs: 12 });
    expect(look).toMatchObject({ state: 'running', secs: null });
    expect(look.progress).toBeCloseTo(0.25, 5);
    expect(pack.progress).toBe(0);
  });
});

describe('background tasks', () => {
  const takes = [{ take: 'kitchen', videos: ['a.mp4'], runs: [{ profile: 'talking-head', outdir: 'o', status: 'partial', master: false, draft: false, running: 'run-2', name: 'Kitchen tour', name_source: 'manual' }] }] as unknown as Take[];
  const run = (over: Partial<Run>): Run => ({ run_id: 'run-1', state: 'running', take: 'kitchen', profile: 'talking-head', started: 900, ended: null, events_run: 'r1', last_event: null, ...over });
  const now = 1000;

  it('keeps the same time and progress between steps, through a pause and across pages, until a new run', () => {
    const clock = new RunClock();
    const view = fold([started(), event('start', 'ingest'), event('progress', 'ingest', { fraction: 0.8 })]);
    const first = clock.measure(run({ left_s: 91 }), view, {}, now);
    expect(first.progress).toBeGreaterThan(0);
    expect(first.left).toBe(91);
    const gap = taskRows([run({})], takes, {}, {}, now, clock).active[0];
    expect(gap).toMatchObject(first);
    expect(clock.measure(run({ left_s: 120 }), fold([started()]), {}, now)).toEqual(first);
    expect(clock.measure(run({ state: 'paused' }), view, {}, now).left).toBeNull();
    expect(clock.measure(run({}), undefined, {}, now)).toEqual(first);
    expect(clock.measure(run({}), undefined, {}, now + 92).left).toBe(0);
    expect(clock.measure(run({ run_id: 'new' }), undefined, {}, now + 92)).toEqual({ progress: null, left: null });
  });
  it('lists a run that is going with its phase, how far it is and its times', () => {
    const view = fold([
      started(),
      event('start', 'ingest', { index: 0, of: 4 }), event('done', 'ingest', { secs: 10, cache: 'miss' }),
      event('start', 'picture', { index: 1, of: 4 }), event('progress', 'picture', { fraction: 0.5, eta_s: 30 }),
    ]);
    const secs = { 'kitchen/talking-head': { ingest: 10, picture: 60, render: 20, qa: 10 } };
    const clock = new RunClock();
    const runs = [run({ run_id: 'run-2' })];
    const streams = { 'kitchen/talking-head': view };
    // A fast replay must not pin the bar ahead of the weighted value while status loads.
    expect(taskRows(runs, takes, streams, {}, now, clock).active[0].progress).toBeNull();
    const { active, finished } = taskRows(runs, takes, streams, secs, now, clock);
    expect(finished).toEqual([]);
    expect(active).toHaveLength(1);
    expect(active[0]).toMatchObject({ id: 'run-2', name: 'Kitchen tour', state: 'running', phase: 'Picture and sound · Planning the picture', elapsed: 100 });
    expect(active[0].progress).toBeCloseTo(0.4, 5);
    expect(active[0].left).toBeGreaterThan(30);
  });
  it('names the step of the last event before the stream has answered, and never trusts the stream of an older run', () => {
    const old = fold([started(), event('run_end', null, { ok: true, failed: null, secs: 3 })]);
    const row = taskRows([run({ last_event: { stage: 'retakes' } as never })], takes, { 'kitchen/talking-head': old }, {}, now).active[0];
    expect(row).toMatchObject({ phase: 'Choosing the moments · Finding retakes', progress: null, left: null });
    expect(taskRows([run({ state: 'paused' })], takes, {}, {}, now).active[0].phase).toBe('Paused');
  });
  it('keeps a finished run for a day, the newest of each project only, and not a draft preview', () => {
    const runs = [
      run({ run_id: 'a', state: 'done', started: 100, ended: 400 }),
      run({ run_id: 'b', state: 'failed', started: 500, ended: 900 }),
      run({ run_id: 'c', state: 'done', take: 'other', started: 0, ended: now - KEEP_FINISHED_S - 1 }),
      run({ run_id: 'd', state: 'done', take: 'third', argv: ['run', 'third', '--tier', 'draft'], ended: 950, events_run: null }),
    ];
    const { active, finished } = taskRows(runs, takes, {}, {}, now);
    expect(active).toEqual([]);
    expect(finished.map((t) => t.id)).toEqual(['b']);
    expect(finished[0]).toMatchObject({ phase: 'Stopped', ended: 900, elapsed: 400 });
  });
  it('writes the time as a clock and an estimate only when there is one', () => {
    expect(taskTime(134, 185)).toBe('2:14 · about 3 min left');
    expect(taskTime(5, null)).toBe('0:05');
    expect(taskTime(61, 20)).toBe('1:01 · under 1 min left');
    expect(taskTime(null, null)).toBe('');
  });
});
