import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// A Session against a fake WebSocket: junk lines are skipped without losing the batch, a dropped socket reconnects
// with backoff, and the server's replay from the top (a new run_start) rebuilds the same state, not a doubled one.
class FakeWS {
  static all: FakeWS[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  constructor(readonly url: string) {
    FakeWS.all.push(this);
  }
  close() {}
  send(lines: unknown[]) {
    for (const l of lines) this.onmessage?.({ data: typeof l === 'string' ? l : JSON.stringify(l) });
  }
}

const ev = (seq: number, e: Record<string, unknown>) => ({ schema: 'rushes.event/1', seq, t: 1000 + seq, run: 'r1', stage: null, ...e });
const replay = [
  ev(0, { type: 'run_start', stages: ['ingest', 'cut'], take: 't', profile: 'p', outdir: 'o' }),
  ev(1, { type: 'start', stage: 'ingest', layer: 'source', index: 0, of: 2 }),
  ev(2, { type: 'done', stage: 'ingest', secs: 1, cache: 'miss' }),
  ev(3, { type: 'start', stage: 'cut', layer: 'words', index: 1, of: 2 }),
];

describe('Session event stream', () => {
  beforeEach(() => {
    FakeWS.all = [];
    vi.useFakeTimers();
    vi.stubGlobal('WebSocket', FakeWS);
    vi.stubGlobal('requestAnimationFrame', (f: () => void) => setTimeout(f, 0) as unknown as number);
    vi.stubGlobal('cancelAnimationFrame', (h: number) => clearTimeout(h));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('opens the first finished render even when the last poll beat the socket, once', async () => {
    const { app } = await import('../../src/lib/app.svelte');
    vi.spyOn(app.client, 'runs').mockResolvedValueOnce([
      { take: 't', profile: 'p', run_id: 'building', events_run: 'r1', state: 'running' },
    ]).mockResolvedValue([]);
    const { Session } = await import('../../src/lib/session.svelte');
    const s = new Session('t', 'p');
    vi.spyOn(s, 'refresh').mockResolvedValue();
    vi.spyOn(s.edits, 'refresh').mockResolvedValue();
    s.conn = 'norun';
    await s.refreshRun();
    await s.refreshRun();
    expect(s.active).toBeNull();
    const finished = [
      ev(0, { type: 'run_start', stages: ['render'], take: 't', profile: 'p' }),
      ev(1, { type: 'start', stage: 'render', index: 0, of: 1 }),
      ev(2, { type: 'done', stage: 'render', secs: 1, cache: 'miss' }),
      ev(3, { type: 'run_end', ok: true, secs: 1 }),
    ];
    FakeWS.all[0].send(finished);
    vi.advanceTimersByTime(1);
    expect(s.ready).toBe(0);
    s.ready = null;
    FakeWS.all[0].send(finished);
    vi.advanceTimersByTime(1);
    expect(s.ready).toBeNull();

    // A new result arrives before History has answered. The second change was
    // made during the build and must be the only one still waiting.
    s.applying = 1;
    s.edits.view = {
      changes: [], versions: [], undo: null, redo: null, total: 2, written: true,
      waiting: { count: 2, stages: ['render'], pieces: [], seconds: 12, kept: false, say: '' },
    };
    expect(s.unbuilt).toBe(1);
    FakeWS.all[0].send(finished.map(e => ({ ...e, run: 'r2' })));
    vi.advanceTimersByTime(1);
    expect(s.ready).toBe(1);
    expect(s.applying).toBe(0);
    expect(s.unbuilt).toBe(1);
    s.close();
  });

  it('skips junk, reconnects after a drop, and a replay from the top gives the same state', async () => {
    const { app } = await import('../../src/lib/app.svelte');
    vi.spyOn(app.client, 'eventsUrl').mockReturnValue('ws://127.0.0.1/api/events/t?profile=p');
    vi.spyOn(app.client, 'runs').mockResolvedValue([]);
    const { Session } = await import('../../src/lib/session.svelte');
    const s = new Session('t', 'p');
    (s as unknown as { connect(): void }).connect();
    const ws1 = FakeWS.all[0];
    ws1.onopen?.();
    expect(s.conn).toBe('live');
    ws1.send([replay[0], 'not json', 'null', [1, 2], { type: 'run_start' }, { nope: true }, ...replay.slice(1)]);
    vi.advanceTimersByTime(1);
    expect(s.run.order).toEqual(['ingest', 'cut']);
    expect(s.run.stages.ingest.status).toBe('done');
    expect(s.run.stages.cut.status).toBe('running');
    const before = JSON.stringify(s.run.stages);

    ws1.onclose?.({ code: 1006 });
    expect(s.conn).toBe('retrying');
    vi.advanceTimersByTime(499);
    expect(FakeWS.all).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(FakeWS.all).toHaveLength(2);
    const ws2 = FakeWS.all[1];
    ws2.onopen?.();
    ws2.send(replay);
    vi.advanceTimersByTime(1);
    expect(s.conn).toBe('live');
    expect(JSON.stringify(s.run.stages)).toBe(before);
    expect(s.run.log.filter((l) => l.text.includes('ingest')).length).toBeLessThan(5);

    ws2.onclose?.({ code: 4404 });
    expect(s.conn).toBe('norun');
    vi.advanceTimersByTime(20_000);
    expect(FakeWS.all).toHaveLength(2); // 4404 waits for a run, it does not retry on a timer
    s.close();
  });
});

it('keeps skipped profile keys pending after Apply', async () => {
  const { app } = await import('../../src/lib/app.svelte');
  const { Session } = await import('../../src/lib/session.svelte');
  const s = new Session('t', 'p');
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  try {
    s.changes = [{ id: 'band', label: 'Move captions', profile: { 'captions.position': 0.8, 'captions.size': 0.05 } }];
    await s.dropApplied([], [{ path: 'profile.captions.size', source: 'profile', op: 'set', value: 0.05 }]);
    expect(s.feedbackFile().profile).toEqual({ 'captions.position': 0.8 });
    expect(save).toHaveBeenCalledWith('t', 'p', s.feedbackFile(), 'none');
  } finally {
    save.mockRestore();
  }
});

it('keeps a change that was made again after it was sent to the run (#1050)', async () => {
  const { app } = await import('../../src/lib/app.svelte');
  const { Session } = await import('../../src/lib/session.svelte');
  const s = new Session('t', 'p');
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  const at = (time: number) => ({ id: 'graphic:l3', label: '', fb: { id: 'graphic:l3', rev: '1', action: 'change', time } }) as never;
  const cut = { id: 'cut:a', label: '', fb: { id: 'cut:a', rev: '1', action: 'change', edges: { src1: 2 } } } as never;
  try {
    s.changes = [at(1), cut];
    s.sent = s.changes;
    s.changes = [at(3), cut];
    await s.written({ applied: [{ id: 'graphic:l3', action: 'change' }, { id: 'cut:a', action: 'change' }], conflicts: [], changes: [], edits_changed: true, next: null, warnings: [] });
    expect(s.changes).toEqual([at(3)]);
    expect(save).toHaveBeenCalledOnce();
  } finally {
    save.mockRestore();
  }
});
