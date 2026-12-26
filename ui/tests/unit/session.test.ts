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

describe('the last answer about a decision counts, whatever it is about (#394)', () => {
  const T = 'transition:118d81aeda';
  const no = (id: string) => ({ id, rev: '1', action: 'reject' as const });
  const as = (id: string, fields: object) => ({ id, rev: '1', label: 'x', fb: fields }) as never;
  const change = (id: string, fields: object) => ({ id, rev: '1', action: 'change' as const, ...fields });
  const vote = (s: { edit: (f: never) => void }, id: string, action: string) => s.edit(((fb: { votes: object }, changes: unknown[]) => ({ fb: { ...fb, votes: { ...fb.votes, [id]: { action, rev: '1' } } }, changes })) as never);
  const KINDS: [string, object][] = [
    ['caption:0123456789', { text: 'New' }], ['chapter:0123456789', { title: 'New' }], ['broll:0123456789', { hold: 2 }],
    ['cut:0123456789', { edges: { src1: 2 } }], ['cut:0123456780', { words: { out: ['word:main:1-2'] } }],
    ['graphic:lower-third:0123456789', { place: 'top-left' }], ['move:0123456789', { params: { scale: 2 } }], [T, { style: 'dissolve' }],
  ];
  async function open(file?: object) {
    const { app } = await import('../../src/lib/app.svelte');
    const { Session } = await import('../../src/lib/session.svelte');
    sessionStorage.clear();
    const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ decisions: [], notes: [], ...file } as never);
    const s = new Session('t', 'p');
    await s.loadFeedback();
    return { s, save, read, Session };
  }
  afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear(); });

  it.each(KINDS)('a reject after a change of %s, and a change after a reject', async (id, fields) => {
    const { s } = await open();
    s.edit((fb, changes) => ({ fb, changes: [...changes, as(id, fields)] }));
    vote(s, id, 'reject');
    expect(s.changes).toEqual([]); // "Apply 1 change", not 2
    expect(s.feedbackFile().decisions).toEqual([no(id)]);
    s.undo();
    expect(s.feedbackFile().decisions).toMatchObject([change(id, fields)]);
    s.redo();
    s.edit((fb, changes) => ({ fb, changes: [...changes, as(id, fields)] }));
    expect(s.fb.votes).toEqual({});
    expect(s.feedbackFile().decisions).toMatchObject([change(id, fields)]);
  });

  it('Keep leaves the words that were changed, and takes a proposed reject away', async () => {
    const { s } = await open();
    const [id, fields] = KINDS[0];
    s.edit((fb, changes) => ({ fb, changes: [...changes, as(id, fields), { id: KINDS[3][0], action: 'reject', label: 'remove this' } as never] }));
    vote(s, id, 'approve');
    vote(s, KINDS[3][0], 'approve');
    expect(s.feedbackFile().decisions).toMatchObject([change(id, fields), { id: KINDS[3][0], action: 'approve' }]);
  });

  it.each(KINDS)('what the chat says about %s takes the place of an older choice that is not saved', async (id, fields) => {
    const { s, save, read } = await open({ rev: 'a' });
    const other = 'removed:0123456789';
    vote(s, id, 'reject');
    vote(s, other, 'reject');
    read.mockResolvedValue({ decisions: [change(id, fields)], notes: [{ t: 1, text: 'theirs' }], rev: 'b' } as never);
    await s.loadFeedback([id]);
    expect(s.feedbackFile().decisions).toMatchObject([no(other), change(id, fields)]);
    expect(s.feedbackFile().notes).toEqual([{ t: 1, text: 'theirs' }]);
    await s.saveFeedback();
    expect(save.mock.calls.map((c) => c[3])).toEqual(['b']); // no answer of this page: nothing is taken out and put in again
    s.undo();
    s.undo();
    expect(s.feedbackFile().decisions).toMatchObject([change(id, fields)]);
  });

  it('the same said again in the chat is newer than a look chosen since', async () => {
    const file = { decisions: [change(T, { style: 'dissolve', duration_s: 0.4 })], notes: [], rev: 'a' };
    const { s } = await open(file);
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((c) => c.id !== T), as(T, { style: 'whip' })] }));
    await s.loadFeedback([T]);
    expect(s.feedbackFile().decisions).toMatchObject(file.decisions);
    expect(s.fb.dirty).toBe(false);
  });

  it.each(KINDS)('what the chat took back about %s is not saved again by a page with other drafts', async (id, fields) => {
    const { s, read } = await open({ decisions: [change(id, fields)], profile: { 'captions.size': 0.05 }, rev: 'a' });
    vote(s, 'removed:0123456789', 'reject');
    read.mockResolvedValue({ decisions: [], notes: [], rev: 'b' } as never);
    await s.loadFeedback([]);
    expect(s.feedbackFile()).toMatchObject({ decisions: [no('removed:0123456789')] });
    expect(s.feedbackFile().profile).toBeUndefined();
    s.undo();
    expect(s.feedbackFile().decisions).toEqual([]);
    expect(s.fb.dirty).toBe(false);
    s.redo();
    expect(s.feedbackFile().decisions).toEqual([no('removed:0123456789')]);
  });

  it('Redo does not bring back what the chat took back, and a message a run picked up is read', async () => {
    const [id, fields] = KINDS[0];
    const { s, read } = await open({ decisions: [change(id, fields)], rev: 'a' });
    vote(s, 'removed:0123456789', 'reject');
    vote(s, 'removed:9876543210', 'reject');
    s.undo();
    read.mockResolvedValue({ decisions: [], notes: [], rev: 'b' } as never);
    await (s as unknown as { pickedUp(w: object): Promise<void> }).pickedUp({ id: 'w', kind: 'chat', state: 'applied' });
    s.redo();
    expect(s.feedbackFile().decisions?.map((d) => d.id)).toEqual(['removed:0123456789', 'removed:9876543210']);
  });

  it('Keep on a transition takes back the look chosen before it', async () => {
    const { s } = await open();
    s.edit((fb, changes) => ({ fb, changes: [...changes, as(T, { style: 'whip' })] }));
    vote(s, T, 'approve');
    expect(s.feedbackFile().decisions).toEqual([{ id: T, rev: '1', action: 'approve' }]);
  });

  it('a note the chat took back goes, and mine stays', async () => {
    const { s, read } = await open({ decisions: [], notes: [{ t: 1, text: 'from the chat' }] });
    s.edit((fb, changes) => ({ fb: { ...fb, notes: [...fb.notes, { t: 2, text: 'mine' }] }, changes }));
    read.mockResolvedValue({ decisions: [], notes: [], rev: 'b' } as never);
    await s.loadFeedback([]);
    expect(s.feedbackFile().notes).toEqual([{ t: 2, text: 'mine' }]);
  });

  it('a choice made here on top of what the chat took back stays', async () => {
    const [id] = KINDS[0];
    const { s, read } = await open({ decisions: [change(id, { text: 'Theirs' })], rev: 'a' });
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((c) => c.id !== id), as(id, { text: 'Mine' })] }));
    read.mockResolvedValue({ decisions: [], notes: [], rev: 'b' } as never);
    await s.loadFeedback([]);
    expect(s.feedbackFile().decisions).toMatchObject([change(id, { text: 'Mine' })]);
  });

  it.each(KINDS)('%s given again over the same that still stands is a new answer', async (id, fields) => {
    for (const again of ['reject', 'change']) {
      const { s, save } = await open({ decisions: [again === 'reject' ? no(id) : change(id, fields)] });
      if (again === 'reject') s.edit((fb, changes) => ({ fb: { ...fb, votes: {} }, changes }));
      else s.edit((fb) => ({ fb, changes: [] }));
      if (again === 'reject') vote(s, id, 'reject');
      else s.edit((fb, changes) => ({ fb, changes: [...changes, as(id, fields)] }));
      expect(s.fb.dirty).toBe(true);
      save.mockClear();
      await s.saveFeedback();
      expect(save.mock.calls.map((c) => c[2].decisions?.length)).toEqual([0, 1]);
    }
  });

  it('a value and a note given again over the same that still stands are new answers', async () => {
    const note = { t: 1, text: 'remove this caption' };
    const { s, save } = await open({ decisions: [], profile: { 'sound.music_start': 2 }, notes: [note] });
    const value = () => ({ id: 'music', label: 'x', profile: { 'sound.music_start': 2 } });
    s.edit((fb) => ({ fb: { ...fb, notes: [] }, changes: [] }));
    expect(s.fb.dirty).toBe(true);
    s.edit((fb) => ({ fb: { ...fb, notes: [{ ...note }] }, changes: [value()] }));
    expect(s.fb.dirty).toBe(true);
    await s.saveFeedback();
    expect(save.mock.calls.map((c) => [c[2].profile, c[2].notes])).toEqual([[undefined, []], [{ 'sound.music_start': 2 }, [note]]]);
    expect(s.fb.dirty).toBe(false);
  });

  it('a value that only stood in the file leaves the list after Apply', async () => {
    const { s } = await open({ decisions: [], profile: { 'captions.position': 0.8 }, notes: [] });
    s.changes = [{ id: 'music', label: 'x', profile: { 'captions.position': 0.8 } }];
    await s.dropApplied(['profile:captions.position'], []);
    expect(s.changes).toEqual([]);
  });

  it('a value changed again while Apply was on its way stays', async () => {
    const at = (v: number) => ({ id: 'profile:captions.position', label: 'x', profile: { 'captions.position': v } });
    for (const [ids, applied] of [[['profile:captions.position'], []], [[], [{ path: 'profile.captions.position', op: 'set' as const, value: 0.7, source: 'profile' }]]] as const) {
      const { s } = await open();
      s.changes = [at(0.7)];
      s.sent = s.changes;
      s.changes = [at(0.9)];
      await s.dropApplied(ids, [...applied]);
      expect(s.changes).toEqual([at(0.9)]);
    }
  });

  it('lines of words keep a name of their own, and a question has one answer', async () => {
    const line = (id: string, label: string, answer = false) => ({ id, label, ...(answer ? { answer } : {}) });
    const { withChanges } = await import('../../src/lib/changes');
    const file = (...changes: ReturnType<typeof line>[]) => withChanges({ schema: 'rushes.feedback/1' }, changes);
    const { s, read } = await open(file(line('a', 'A'), line('b', 'B')));
    s.edit((fb, changes) => ({ fb, changes: [...changes, line('q1', 'yes', true)] }));
    read.mockResolvedValue({ ...file(line('b', 'B'), line('c', 'C'), line('q1', 'no', true)), rev: 'b' } as never);
    await s.loadFeedback([]);
    expect(s.changes.map((c) => c.label).sort()).toEqual(['B', 'C', 'yes']);
    expect(new Set(s.changes.map((c) => c.id)).size).toBe(3);
  });

  it('lines of words another page wrote come along, and what it took out goes', async () => {
    const line = (label: string, t?: number) => ({ id: label, label, ...(t === undefined ? {} : { t }) });
    const { withChanges } = await import('../../src/lib/changes');
    const file = (...changes: ReturnType<typeof line>[]) => withChanges({ schema: 'rushes.feedback/1' }, changes);
    const { s, read } = await open(file(line('old line'), line('old note', 1)));
    vote(s, 'removed:0123456789', 'reject');
    s.edit((fb, changes) => ({ fb, changes: [...changes, line('mine', 5)] }));
    read.mockResolvedValue({ ...file(line('direction: warmer music'), line('move caption', 2)), rev: 'b' } as never);
    await s.loadFeedback([]);
    expect(s.changes.map((c) => c.label).sort()).toEqual(['direction: warmer music', 'mine', 'move caption']);
    expect(s.feedbackFile().text).toBe('[proposed] direction: warmer music');
  });

  it('Save feedback stays dark after a reload when nothing is different', async () => {
    const { s, read } = await open();
    vote(s, T, 'reject');
    s.edit((fb, changes) => ({ fb: { ...fb, votes: {} }, changes })); // given and taken back here
    read.mockResolvedValue({ decisions: [no(T)], notes: [] } as never); // and then somebody else rejects it
    await s.loadFeedback();
    expect(s.fb.dirty).toBe(false);
  });

  it('a draft is found again when the file has its decisions in another order', async () => {
    const [a, b] = ['caption:aaaaaaaaaa', 'caption:bbbbbbbbbb'];
    const { s, save, read, Session } = await open({ decisions: [{ id: a, rev: '1', action: 'approve' }, no(b)] });
    s.edit((fb, changes) => ({ fb, changes: [...changes, as(a, { text: 'One' })] })); // stands in the place of the Keep
    await s.saveFeedback();
    s.edit((fb, changes) => ({ fb: { ...fb, notes: [{ t: 1, text: 'mine' }] }, changes }));
    read.mockResolvedValue(save.mock.calls.at(-1)?.[2] as never);
    const again = new Session('t', 'p');
    await again.loadFeedback();
    expect(again.feedbackFile().notes).toEqual([{ t: 1, text: 'mine' }]);
  });
});
