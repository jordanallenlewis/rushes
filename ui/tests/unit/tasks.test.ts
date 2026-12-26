import { describe, expect, it } from 'vitest';
import { reduceAll } from '../../src/lib/runModel';
import type { RunView } from '../../src/lib/runModel';
import { phaseShares, phases } from '../../src/lib/runState';
import { Pacer, type Pace } from '../../src/lib/pace';
import { KEEP_FINISHED_S, ownView, taskRows, taskTime } from '../../src/lib/tasks.svelte';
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
  const NONE: Pace = { progress: null, left: null, text: '' };
  /** What a page has of the runs: the events that were read, and the seconds each step took before. */
  const see = (view?: RunView, expected: Record<string, number> = {}) => ({
    view: (r: Run) => ownView(r, view),
    expected: () => expected,
    pace: (r: Run) => { const own = ownView(r, view); return own ? new Pacer().read({ key: 'k', run: own, expected, now, paused: r.state === 'paused' }) : NONE; },
  });

  it('says how a run ended: what it waits for, what the check said, or that it stopped', () => {
    const over = (state: Run['state'], error: object, data: object = {}) => taskRows([run({ state, ended: 990, envelope: { error, data } as never })], takes, now, see()).finished[0];
    expect(over('waiting', { kind: 'needs_answer', message: 'x' })).toMatchObject({ phase: 'Waiting for your storyboard', waits: 'storyboard' });
    expect(over('waiting', { kind: 'gate_failed', message: 'review.signoff is on' })).toMatchObject({ phase: 'Waiting for you', waits: 'signoff' });
    expect(over('failed', { kind: 'gate_failed', stage: 'qa', message: 'x' }, { failed_checks: [{}] })).toMatchObject({ phase: '1 check failed', waits: null });
    expect(over('failed', { kind: 'stage_failed', message: 'x' })).toMatchObject({ phase: 'Stopped', waits: null });
    expect(over('failed', { kind: 'gate_failed', stage: 'audio', message: 'x' }, { failed_checks: [{}], master: '/x/master.mp4' })).toMatchObject({ phase: 'Stopped' });
    expect(over('failed', { kind: 'gate_failed', stage: 'qa', message: 'QA failed storyboard_match' }, { failed_checks: [{}] })).toMatchObject({ phase: '1 check failed', waits: null });
  });

  it('a run that waited waits no more once it was approved or signed', () => {
    const now_ = (ready: 'storyboard' | 'signoff' | undefined, status = 'done', waits_for?: string) => taskRows([run({ state: 'waiting', ended: 990, envelope: { error: { kind: 'needs_answer', message: 'x' }, data: {} } as never })], [{ ...takes[0], runs: [{ ...takes[0].runs[0], running: null, status, ready, waits_for }] }] as never, now, see()).finished[0];
    expect(now_('storyboard')).toMatchObject({ phase: 'Storyboard approved', waits: null });
    expect(now_('signoff')).toMatchObject({ phase: 'All signed', waits: null });
    // a draft or a run from the command line went on since
    expect(now_(undefined)).toMatchObject({ phase: 'Ready', waits: null });
    expect(now_(undefined, 'partial')).toMatchObject({ phase: 'Stopped', waits: null });
    expect(now_(undefined, 'waiting')).toMatchObject({ phase: 'Waiting for your storyboard', waits: 'storyboard' });
    // the next run was held for something else
    expect(now_(undefined, 'waiting', 'signoff')).toMatchObject({ phase: 'Waiting for you', waits: 'signoff' });
  });

  it('lists a run that is going with its phase, how far it is and its times', () => {
    const view = fold([
      started(),
      event('start', 'ingest', { index: 0, of: 4 }), event('done', 'ingest', { secs: 10, cache: 'miss' }),
      event('start', 'picture', { index: 1, of: 4 }), event('progress', 'picture', { fraction: 0.5, eta_s: 30 }),
    ]);
    const secs = { ingest: 10, picture: 60, render: 20, qa: 10 };
    const { active, finished } = taskRows([run({ run_id: 'run-2' })], takes, now, see(view, secs));
    expect(finished).toEqual([]);
    expect(active).toHaveLength(1);
    expect(active[0]).toMatchObject({ id: 'run-2', name: 'Kitchen tour', state: 'running', phase: 'Picture and sound · Planning the picture', elapsed: 100 });
    expect(active[0].progress).toBeCloseTo(0.4, 5);
    expect(active[0].time).toBe('about 1 min left');
  });
  it('names the step of the last event before the stream has answered, and never trusts the stream of an older run', () => {
    const old = fold([started(), event('run_end', null, { ok: true, failed: null, secs: 3 })]);
    const row = taskRows([run({ events_run: 'r2', last_event: { stage: 'retakes' } as never })], takes, now, see(old)).active[0];
    expect(row).toMatchObject({ phase: 'Choosing the moments · Finding retakes', progress: null, time: '' });
    expect(taskRows([run({ state: 'paused' })], takes, now, see()).active[0].phase).toBe('Paused');
  });
  it('keeps a finished run for a day, the newest of each project only, and not a draft preview', () => {
    const runs = [
      run({ run_id: 'a', state: 'done', started: 100, ended: 400 }),
      run({ run_id: 'b', state: 'failed', started: 500, ended: 900 }),
      run({ run_id: 'c', state: 'done', take: 'other', started: 0, ended: now - KEEP_FINISHED_S - 1 }),
      run({ run_id: 'd', state: 'done', take: 'third', argv: ['run', 'third', '--tier', 'draft'], ended: 950, events_run: null }),
    ];
    const { active, finished } = taskRows(runs, takes, now, see());
    expect(active).toEqual([]);
    expect(finished.map((t) => t.id)).toEqual(['b']);
    expect(finished[0]).toMatchObject({ phase: 'Stopped', ended: 900, elapsed: 400 });
  });
  it('writes the time as a clock and an estimate only when there is one', () => {
    expect(taskTime(134, 'about 3 min left')).toBe('2:14 · about 3 min left');
    expect(taskTime(5, '')).toBe('0:05');
    expect(taskTime(61, 'under 1 min left')).toBe('1:01 · under 1 min left');
    expect(taskTime(null, '')).toBe('');
  });
});
