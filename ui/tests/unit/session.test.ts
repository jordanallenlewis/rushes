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

describe('an answer about a transition leaves with the Apply that did it (#394)', () => {
  const T = 'transition:118d81aeda';
  const C = 'caption:0123456789';
  const no = (id: string) => ({ id, rev: '1', action: 'reject' });
  const dissolve = { id: T, rev: '2', label: 'Dissolve', fb: { style: 'dissolve', duration_s: 0.4 } } as never;
  const answer = (...ids: string[]) => ({ applied: ids.map((id) => ({ id, action: 'x' })), conflicts: [], changes: [], edits_changed: true, next: null, warnings: [] }) as never;

  async function open() {
    const { app } = await import('../../src/lib/app.svelte');
    const { Session } = await import('../../src/lib/session.svelte');
    const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
    const s = new Session('t', 'p');
    const send = () => { s.sent = s.changes; s.sentVotes = s.fb.votes; return s.feedbackFile().decisions; };
    return { s, save, send };
  }
  const reject = (s: { edit: (f: never) => void }, id: string) => s.edit(((fb: { votes: object }, changes: unknown[]) => ({ fb: { ...fb, votes: { ...fb.votes, [id]: { action: 'reject', rev: '1' } } }, changes })) as never);
  afterEach(() => vi.restoreAllMocks());

  it('rejected, chosen again, then only a caption: the old reject is not sent again', async () => {
    const { s, save, send } = await open();
    reject(s, T);
    expect(send()).toMatchObject([no(T)]);
    await s.written(answer(T));
    expect(s.feedbackFile().decisions).toEqual([]);
    expect(save).toHaveBeenCalledTimes(1);
    s.edit((fb, changes) => ({ fb, changes: [...changes, dissolve] }));
    expect(send()).toMatchObject([{ id: T, action: 'change', style: 'dissolve' }]);
    await s.written(answer(T));
    reject(s, C);
    expect(send()).toMatchObject([no(C)]);
    await s.written(answer(C));
    expect(s.feedbackFile().decisions).toMatchObject([no(C)]); // a caption's answer stays in the list, as before
  });

  it('takes out a reject that an applied change took the place of, whatever it is about', async () => {
    const { s, send } = await open();
    reject(s, C);
    s.edit((fb, changes) => ({ fb, changes: [...changes, { id: C, label: 'x', fb: { text: 'New' } } as never] }));
    send();
    await s.written(answer(C));
    expect(s.feedbackFile().decisions).toEqual([]);
  });

  it('takes the same answer out and puts it in again when it is given again over one that still stands', async () => {
    const { app } = await import('../../src/lib/app.svelte');
    const { s, save, send } = await open();
    vi.spyOn(app.client, 'feedback').mockResolvedValue({ decisions: [no(T)], notes: [], rev: 'r0' } as never);
    await s.loadFeedback();
    expect(s.fb.dirty).toBe(false); // read, not given
    reject(s, C);
    await s.saveFeedback();
    expect(save).toHaveBeenCalledTimes(1);
    s.edit((fb, changes) => ({ fb: { ...fb, votes: { [C]: fb.votes[C] } }, changes }));
    reject(s, T);
    expect(s.fb.dirty).toBe(true);
    await s.saveFeedback();
    expect(save.mock.calls.slice(1).map((c) => (c[2].decisions ?? []).map((d) => d.id))).toEqual([[C], [C, T]]);
    expect(s.fb.dirty).toBe(false);
    send();
    s.edit((fb, changes) => ({ fb: { ...fb, votes: {} }, changes }));
    s.undo();
    expect(s.fb.dirty).toBe(false);
  });

  it('keeps what was given again through a note, an undo of something else, a reload and half a save', async () => {
    const { app } = await import('../../src/lib/app.svelte');
    const { Session } = await import('../../src/lib/session.svelte');
    sessionStorage.clear();
    const { s, save } = await open();
    const old = { ...no(T), note: 'no' };
    vi.spyOn(app.client, 'feedback').mockImplementation(async () => ({ ...(save.mock.calls.at(-1)?.[2] ?? { decisions: [old], notes: [] }), rev: 'r0' }) as never);
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: { ...fb, votes: {} }, changes }));
    reject(s, T);
    reject(s, C);
    s.undo();
    s.redo();
    s.undo();
    expect(s.fb.dirty).toBe(true);
    const reloaded = new Session('t', 'p');
    await reloaded.loadFeedback();
    expect(reloaded.fb.dirty).toBe(true);
    save.mockResolvedValueOnce({}).mockRejectedValueOnce(new Error('gone'));
    vi.spyOn(app, 'error').mockImplementation(() => {});
    expect(await reloaded.saveFeedback()).toBe(false);
    save.mock.calls.pop(); // the second half never arrived
    const again = new Session('t', 'p');
    await again.loadFeedback();
    expect(again.feedbackFile().decisions).toMatchObject([no(T)]);
    save.mockResolvedValue({});
    expect(await again.saveFeedback()).toBe(true);
    expect(save.mock.calls.map((c) => (c[2].decisions ?? []).map((d) => d.id))).toEqual([[], [T]]);
    expect(again.fb.dirty).toBe(false);
    sessionStorage.clear();
  });

  it('keeps a look that was picked while the reject before it was on its way', async () => {
    const { s, send } = await open();
    reject(s, T);
    send();
    s.edit((fb, changes) => ({ fb, changes: [...changes, dissolve] }));
    await s.written(answer(T));
    expect(s.feedbackFile().decisions).toMatchObject([{ id: T, action: 'change', style: 'dissolve' }]);
  });

  it('keeps a reject that was given while the change before it was on its way', async () => {
    const { s, send } = await open();
    s.edit((fb, changes) => ({ fb, changes: [...changes, dissolve] }));
    send();
    reject(s, T);
    await s.written(answer(T));
    expect(s.feedbackFile().decisions).toMatchObject([no(T)]);
  });
});
