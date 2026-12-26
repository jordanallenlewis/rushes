import { describe, expect, it } from 'vitest';
import { ago, interrupted, leadRun, orderRuns, runTime, type RunRow, runDot, runStatusText, viewOf } from '../../src/lib/runs';

const row = (profile: string, extra: Partial<RunRow> = {}): RunRow => ({ profile, outdir: '', status: 'partial', master: false, draft: false, running: null, ...extra });

describe('runs (#16, #18)', () => {
  it('leads with the running run, then the newest', () => {
    const old = row('screen-tutorial', { status: 'failed', updated: 100 });
    const live = row('walkthrough', { running: 'r1', updated: 50 });
    const fresh = row('talking-head', { updated: 200 });
    expect(leadRun([old, live, fresh])?.profile).toBe('walkthrough');
    expect(leadRun([old, fresh])?.profile).toBe('talking-head');
    expect(leadRun([{ ...old, elsewhere: true }, fresh])?.profile).toBe('screen-tutorial'); // it runs in a terminal
    expect(orderRuns([old, fresh]).map((r) => r.profile)).toEqual(['talking-head', 'screen-tutorial']);
  });

  it('falls back to stage times from status, and keeps serve order when nothing is known', () => {
    const a = row('a');
    const b = row('b');
    expect(leadRun([a, b])?.profile).toBe('a');
    expect(leadRun([a, b], { b: 10, a: 5 })?.profile).toBe('b');
    expect(runTime(a, { schema: 's', take: 't', profile: 'a', stages: { x: { status: 'done', at: '2026-12-08T17:00:00Z' }, y: { status: 'done', at: '2026-12-09T17:00:00Z' } } })).toBe(Date.parse('2026-12-09T17:00:00Z') / 1000);
  });

  it('recognises a run stopped half-way (kind interrupted) and counts the kept stages', () => {
    const st = { schema: 's', take: 't', profile: 'p', stages: { a: { status: 'done' }, b: { status: 'done' }, matte: { status: 'failed', kind: 'interrupted', error: 'interrupted', at: '2026-12-08T17:21:04Z' } } };
    expect(interrupted(st)).toEqual({ stage: 'matte', at: Date.parse('2026-12-08T17:21:04Z') / 1000, done: 2 });
    expect(interrupted({ ...st, stages: { a: { status: 'failed', kind: 'stage_failed' } } })).toBeNull();
    expect(interrupted(null)).toBeNull();
    // its process was killed: the step had no time to say that it stopped
    expect(interrupted({ ...st, stages: { a: { status: 'done' }, matte: { status: 'running', at: '2026-12-08T17:21:04Z' } } })).toMatchObject({ stage: 'matte', done: 1 });
  });

  it('says how long ago', () => {
    expect(ago(1000, 1030)).toBe('just now');
    expect(ago(1000, 1000 + 300)).toBe('5 min ago');
    expect(ago(1000, 1000 + 7200)).toBe('2 h ago');
    expect(ago(1000, 1000 + 86400)).toBe('1 day ago');
    expect(ago(null)).toBe('');
  });
  it('gives a run the same words and the same dot everywhere', () => {
    const says = (extra: Partial<RunRow>) => [runStatusText(row('p', extra)), runDot(row('p', extra)), viewOf(row('p', extra))];
    expect(says({ status: 'waiting', waits_for: 'storyboard' })).toEqual(['Waiting for your storyboard', 'ask', 'storyboard']);
    expect(says({ status: 'waiting', waits_for: 'signoff' })).toEqual(['Waiting for you', 'ask', 'review']);
    expect(says({ status: 'failed', checks_failed: 2, master: true })).toEqual(['2 checks failed', 'warning', 'run']);
    expect(says({ status: 'done', master: true, ready: 'signoff' })).toEqual(['All signed', 'ask', 'run']);
    expect(says({ status: 'partial', ready: 'storyboard' })).toEqual(['Storyboard approved', 'ask', 'run']);
    expect(says({ status: 'waiting', waits_for: 'storyboard', running: 'r' })).toEqual(['Running', 'live', 'run']);
    expect(runDot(undefined)).toBe('none');
  });
});
