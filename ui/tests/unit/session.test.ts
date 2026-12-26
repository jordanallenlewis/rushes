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
  const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'none' });
  await s.loadFeedback();
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  try {
    s.changes = [{ id: 'band', label: 'Move captions', profile: { 'captions.position': 0.8, 'captions.size': 0.05 } }];
    await s.dropApplied([], [{ path: 'profile.captions.size', source: 'profile', op: 'set', value: 0.05 }]);
    expect(s.feedbackFile().profile).toEqual({ 'captions.position': 0.8 });
    expect(save).toHaveBeenCalledWith('t', 'p', s.feedbackFile(), 'none', false, expect.anything(), expect.any(String));
  } finally {
    save.mockRestore();
    read.mockRestore();
  }
});

it('keeps a change that was made again after it was sent to the run (#1050)', async () => {
  const { app } = await import('../../src/lib/app.svelte');
  const { Session } = await import('../../src/lib/session.svelte');
  const s = new Session('t', 'p');
  const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'none' });
  await s.loadFeedback();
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
    read.mockRestore();
  }
});

it('counts only confirmed changes from a mixed Apply', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  const s = new Session('mixed', 'talk');
  s.apply({ stage: 'making', ids: ['caption:a', 'caption:b'], count: 2, before: null });
  await s.written({ applied: [{ id: 'caption:a', action: 'change' }], conflicts: [{ id: 'caption:b', message: 'Changed elsewhere' }], changes: [], edits_changed: true, next: null, warnings: [] });
  expect(s.placeOf('caption:b')).toBeNull();
  expect(s.applying).toMatchObject({ count: 1, ids: ['caption:a'] });
});

it('shows the fresh render even when the final check failed', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  const { reduceAll } = await import('../../src/lib/runModel');
  const s = new Session('checks', 'talk');
  s.apply({ stage: 'making', ids: ['cut:a'], count: 1, before: null });
  const end = ev(4, { type: 'run_end', t: s.openedAt + 10, ok: false, failed: 'qa' });
  s.run = reduceAll([ev(0, { type: 'run_start', stages: ['render', 'qa'] }), ev(1, { type: 'done', stage: 'render', cache: 'miss', secs: 2 }), end] as never);
  s['endOf'](end as never);
  expect(s.placeOf('cut:a')).toBe('in');
  expect(s.videoOf).toBe('r1');
  expect(s.newVideo).toBeNull();
});

it('reconciles a late folder with the completed render in either order', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  const { reduceAll } = await import('../../src/lib/runModel');
  for (let i = 0; i < 20; i++) {
    const take = 'take' + i, path = 'folder/' + take;
    new Session(take, 'p', path).apply({ stage: 'making', ids: ['caption:a'], count: 1, before: 'previous' });
    const s = new Session(take, 'p');
    const end = ev(2, { type: 'run_end', ok: true });
    if (i % 2) s.restore(path);
    s.run = reduceAll([ev(0, { type: 'run_start', stages: ['render'] }), ev(1, { type: 'done', stage: 'render', cache: i % 3 ? 'miss' : 'hit', secs: i }), end] as never);
    s['endOf'](end as never);
    s.restore(path);
    expect(s.placeOf('caption:a')).toBe('in');
    expect(new Session(take, 'p', path).placeOf('caption:a')).toBe('in');
  }
});

it('keeps each confirmed change through later pickups, refusals and the end of the same live run', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  const { reduceAll } = await import('../../src/lib/runModel');
  const s = new Session('live', 'p', 'folder/live');
  const end = ev(2, { type: 'run_end', ok: true, t: s.openedAt + 1 });
  const events = [ev(0, { type: 'run_start', stages: ['render'] })];
  s.run = reduceAll(events as never);
  const ids: string[] = [];
  for (let i = 0; i < 20; i++) {
    const id = 'caption:' + i;
    ids.push(id);
    s.apply({ stage: 'making', ids: [id], count: 1, before: 'previous', ticket: id });
    await s.written({ applied: [{ id, action: 'change' }], changes: [], conflicts: [], edits_changed: true, next: null, warnings: [] }, id);
    expect(s.applying?.ids).toEqual(ids);
  }
  await s['pickedUp']({ kind: 'review', state: 'refused', id: 'other', say: '', why: 'Changed elsewhere', result: null });
  expect(s.applying?.count).toBe(ids.length);
  s.run = reduceAll([...events, ev(1, { type: 'done', stage: 'render', cache: 'miss', secs: 1 }), end] as never);
  s['endOf'](end as never);
  expect(s.newVideo?.changes).toBe(ids.length);
  s.apply({ stage: 'failed', ids, count: ids.length, before: 'previous' });
  for (const id of ids) expect(s.placeOf(id)).toBe('in');
});

it('a refusal belongs to just the request it answers, even after reopening', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  const s = new Session('answers', 'p', 'folder/answers');
  for (const id of ['a', 'b']) s.apply({ stage: 'making', ids: [id], rejects: [id], count: 1, before: 'previous', ticket: id });
  const next = new Session('answers', 'p', 'folder/answers');
  await next['pickedUp']({ id: 'b', kind: 'review', state: 'refused', say: '', why: 'Changed elsewhere', result: null });
  expect(next.placeOf('a')).toBe('next');
  expect(next.placeOf('b')).toBeNull();
  expect(next.settledNow.has('b')).toBe(false);
});

it('ignores a preview that predates the confirmed edit', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  const { app } = await import('../../src/lib/app.svelte');
  const s = new Session('late', 'p');
  const preview = vi.spyOn(app.client, 'previewFeedback').mockResolvedValue({ already: [] } as never);
  const pending = s.preview();
  s.took([{ id: 'cut:a', action: 'reject' }]);
  await pending;
  expect(s.settledNow.has('cut:a')).toBe(true);
  preview.mockRestore();
});

it('recognises a live confirmation on the first load after the render finished', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  const { app } = await import('../../src/lib/app.svelte');
  const { reduceAll } = await import('../../src/lib/runModel');
  const open = () => new Session('confirm', 'p', 'folder/confirm');
  open().apply({ stage: 'making', ids: ['a'], count: 1, before: 'previous', ticket: 'ticket' });
  const s = open();
  s.fbAvailable = true;
  const end = ev(2, { type: 'run_end', ok: true, t: s.openedAt + 1 });
  s.run = reduceAll([ev(0, { type: 'run_start', stages: ['render'] }), ev(1, { type: 'done', stage: 'render', cache: 'miss' }), end] as never);
  s['endOf'](end as never);
  const result = { applied: [{ id: 'a', action: 'change' }], changes: [], conflicts: [] };
  const live = vi.spyOn(app.client, 'planned').mockResolvedValue({ state: 'none', waiting: [{ kind: 'review', id: 'ticket', say: '', state: 'applied', result, why: null }] });
  await s.live.refresh();
  expect(s.placeOf('a')).toBe('in');
  expect(s.newVideo?.changes).toBe(1);
  live.mockRestore();
});

it('a late confirmation cannot remove a newer correction to the same caption', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  const s = new Session('same', 'p', 'folder/same');
  const id = 'caption:1234567';
  for (const text of ['First', 'Second']) {
    s.sent = s.changes = [{ id, label: text, fb: { text } }];
    s.apply({ stage: 'making', ids: [id], count: 1, before: 'previous', ticket: text });
  }
  vi.spyOn(s, 'saveFeedback').mockResolvedValue(true);
  await s.written({ applied: [{ id, action: 'change' }], changes: [], conflicts: [], edits_changed: true, next: null, warnings: [] }, 'First');
  expect(s.changes[0]?.fb?.text).toBe('Second');
  s.saver.close();
});

/** A caption applied during a run, then the page closed before the answer came and the render finished. */
async function reopened(name: string, waiting: unknown[]) {
  const { Session } = await import('../../src/lib/session.svelte');
  const { app } = await import('../../src/lib/app.svelte');
  const { reduceAll } = await import('../../src/lib/runModel');
  const id = 'caption:1234567';
  const file = (text: string) => ({ captions: { decisions: [] }, decisions: [{ id, action: 'change', text }] });
  const { changesFrom } = await import('../../src/lib/changes');
  const first = new Session(name, 'p', `folder/${name}`);
  first.sent = first.changes = changesFrom(file('First') as never);
  expect(first.changes).toHaveLength(1);
  first.apply({ stage: 'making', ids: [id], count: 1, before: 'previous', ticket: 'ticket' });
  const s = new Session(name, 'p', `folder/${name}`);
  s.run = reduceAll([ev(0, { type: 'run_start', stages: ['render'] }), ev(1, { type: 'done', stage: 'render', cache: 'miss' }), ev(2, { type: 'run_end', ok: true })] as never);
  vi.spyOn(app.client, 'planned').mockResolvedValue({ state: 'none', waiting } as never);
  vi.spyOn(app.client, 'feedback').mockResolvedValue(file('First') as never);
  vi.spyOn(s, 'saveFeedback').mockResolvedValue(true);
  return { s, id, file, app, change: (text: string) => changesFrom(file(text) as never) };
}
const answer = { kind: 'review', id: 'ticket', say: '', state: 'applied', why: null, result: { applied: [{ id: 'caption:1234567', action: 'change' }], changes: [], conflicts: [] } };

it.each(['live first', 'feedback first'])('after reopening, an applied correction is not offered again (%s)', async (order) => {
  const { s, id } = await reopened(`order-${order}`, [answer]);
  if (order === 'live first') { await s.live.refresh(); await s.loadFeedback(); }
  else { await s.loadFeedback(); await s.live.refresh(); }
  await vi.waitFor(() => expect(s.placeOf(id)).toBe('in'));
  expect(s.waitingIds()).toEqual([]);
  s.saver.close();
});

it('after reopening, a late answer keeps the newer correction', async () => {
  const { s, id, change } = await reopened('newer', [answer]);
  await s.loadFeedback();
  s.changes = change('Second');
  await s.live.refresh();
  await vi.waitFor(() => expect(s.placeOf(id)).toBe('in'));
  expect(s.waitingIds()).toEqual([id]);
  s.saver.close();
});

it.each([true, false])('a server that started again says from the edit what became of a change (in the edit: %s)', async (there) => {
  const { s, id, app } = await reopened(`restart-${there}`, []);
  const preview = vi.spyOn(app.client, 'previewFeedback').mockResolvedValue({ applied: there ? [] : [{ id, action: 'change' }], already: there ? [{ id, action: 'change' }] : [] } as never);
  await s.loadFeedback();
  await s.live.refresh();
  await vi.waitFor(() => expect(s.placeOf(id)).toBe(there ? 'in' : null));
  expect(s.waitingIds()).toEqual(there ? [] : [id]);
  preview.mockRestore();
  s.saver.close();
});
