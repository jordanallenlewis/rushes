import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { app } from '../../src/lib/app.svelte';
import { reduceAll } from '../../src/lib/runModel';
import { MAX_FOLLOWED, Tasks } from '../../src/lib/tasks.svelte';
import type { Run } from '../../src/lib/types';

class Sock {
  static all: Sock[] = [];
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  closed = false;
  constructor(readonly url: string) { Sock.all.push(this); }
  close() { this.closed = true; }
  say(...events: object[]) { for (const e of events) this.onmessage?.({ data: JSON.stringify(e) }); }
  static get open() { return Sock.all.filter((s) => !s.closed); }
}
const T = 1_700_000_000;
const run = (id: string, over: Partial<Run> = {}): Run => ({ run_id: id, take: id, profile: 'p', state: 'running', started: T, events_run: id, expected: { cut: 60, render: 240 }, ...over });
const ev = (id: string, t: number, type: string, stage: string | null = null, more: object = {}) => ({ schema: 'rushes.event/1', seq: 0, run: id, t: T + t, type, stage, ...more });
const start = (id: string) => ev(id, 0, 'run_start', null, { stages: ['cut', 'render'], take: id, profile: 'p', outdir: '.' });
let hidden = false;
const hide = (v: boolean) => { hidden = v; document.dispatchEvent(new Event('visibilitychange')); };

beforeEach(() => {
  vi.useFakeTimers({ now: T * 1000 });
  Sock.all = [];
  hidden = false;
  vi.stubGlobal('WebSocket', Sock);
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe('following the runs that are going', () => {
  it('has one socket per run however many places show it, and none once nothing does', () => {
    const t = new Tasks();
    t.sync([run('a')]);
    expect(Sock.all).toHaveLength(0);
    const list = t.show();
    const popover = t.show();
    t.sync([run('a'), run('b')]);
    t.sync([run('a'), run('b')]);
    expect(Sock.all).toHaveLength(2);
    popover();
    expect(Sock.open).toHaveLength(2);
    list();
    expect(Sock.open).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0); // the clock rests as well
  });
  it('has none in a tab that is behind another one, and opens them again', () => {
    const t = new Tasks();
    t.show();
    t.sync([run('a')]);
    hide(true);
    expect(Sock.open).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
    hide(false);
    expect(Sock.open).toHaveLength(1);
  });
  it('uses the events a project page has, and lets a paused run and a draft be told apart', () => {
    const t = new Tasks();
    t.show();
    t.sync([run('a')]);
    const view = reduceAll([start('a'), ev('a', 0, 'start', 'cut')] as never);
    const back = t.lend('a', 'p', () => view);
    expect(Sock.open).toHaveLength(0);
    expect(t.pace(run('a')).text).toBe('about 5 min left');
    expect(t.pace(run('a', { state: 'paused' })).text).toBe('');
    back();
    expect(Sock.open).toHaveLength(1);
    t.sync([run('a', { argv: ['run', 'a', '--tier', 'draft'] })]);
    expect(Sock.open).toHaveLength(0);
  });
  it('opens a few at most, and asks slowly for one the server refused', () => {
    const t = new Tasks();
    t.show();
    t.sync(Array.from({ length: 30 }, (_, i) => run(`r${i}`)));
    expect(Sock.all).toHaveLength(MAX_FOLLOWED);
    t.sync([run('r0')]);
    Sock.all[0].onclose?.({ code: 1013 });
    vi.advanceTimersByTime(14_000);
    expect(Sock.all).toHaveLength(MAX_FOLLOWED);
    vi.advanceTimersByTime(2000);
    expect(Sock.all).toHaveLength(MAX_FOLLOWED + 1);
  });
  it('goes by the last event the server tells when the events do not come, and never back when they do', () => {
    const t = new Tasks();
    t.show();
    const r = run('rough', { last_event: ev('rough', 60, 'start', 'render') as never, started: T - 60 });
    t.sync([r]);
    expect(t.pace(r)).toEqual({ progress: null, left: null, text: '' });
    vi.advanceTimersByTime(5000);
    const rough = t.pace(r);
    expect(rough.progress).toBeGreaterThan(0.15);
    expect(rough.text).toBe('about 4 min left');
    Sock.all[0].say(start('rough'), ev('rough', 1, 'start', 'cut'));
    vi.advanceTimersByTime(300);
    expect(t.pace(r).progress).toBeGreaterThanOrEqual(rough.progress!);
  });
  it('asks an older server once for the times, and keeps what it said first', async () => {
    const status = vi.spyOn(app.client, 'status').mockResolvedValue({ stages: { cut: { status: 'done', secs: 60 }, render: { status: 'done', secs: 240 } } } as never);
    const t = new Tasks();
    const r = run('older', { expected: undefined });
    t.lend('older', 'p', () => reduceAll([start('older'), ev('older', 0, 'start', 'cut')] as never));
    expect(t.pace(r).text).toBe('');
    await vi.advanceTimersByTimeAsync(10);
    expect(t.pace(r).text).toBe('about 5 min left');
    status.mockResolvedValue({ stages: {} } as never);
    await vi.advanceTimersByTimeAsync(5000);
    expect(t.pace(r).text).toBe('about 5 min left');
    expect(status).toHaveBeenCalledTimes(1);
  });
});
