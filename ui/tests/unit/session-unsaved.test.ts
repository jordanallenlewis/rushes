import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Decision } from '../../src/lib/reviewModel';
import { addNote, vote } from '../../src/lib/reviewModel';

// #457: "unsaved" comes from what is pending, compared with the feedback file last loaded or saved, not from a flag
// that every edit, undo and redo sets.
const d = { id: 'graphic:lower-third:4a7c19e2b0', rev: 'r1' } as Decision;

async function session() {
  const { app } = await import('../../src/lib/app.svelte');
  const { Session } = await import('../../src/lib/session.svelte');
  return { app, s: new Session('t', 'p', 'folder/t') };
}

afterEach(() => { vi.restoreAllMocks(); localStorage.clear(); sessionStorage.clear(); });

describe('something is unsaved only while something differs from the file', () => {

  it('undoing the only pending change clears it, and redo brings it back', async () => {
    const { s } = await session();
    expect(s.fb.dirty).toBe(false);
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    expect(s.fb.dirty).toBe(true);
    s.undo();
    expect(s.fb.dirty).toBe(false);
    s.redo();
    expect(s.fb.dirty).toBe(true);
  });

  it('after a save, undoing back to the saved state is clean, and undoing past it is not', async () => {
    const { app, s } = await session();
    vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [] });
    const sent: unknown[] = [];
    vi.spyOn(app.client, 'saveFeedback').mockImplementation(async (_t, _p, f) => {
      sent.push(f);
      return {} as never;
    });
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    expect(await s.saveFeedback()).toBe(true);
    expect(s.fb.dirty).toBe(false);
    s.edit((fb, changes) => ({ fb: addNote(fb, 2, 'tighter here'), changes }));
    expect(s.fb.dirty).toBe(true);
    s.undo();
    expect(s.fb.dirty).toBe(false); // the file holds the reject: nothing to save
    s.undo();
    expect(s.fb.dirty).toBe(true); // the file still holds the reject, the studio no longer does
  });

  it('an edit made while the save is on its way is not taken for stored, and follows', async () => {
    const { app, s } = await session();
    vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [] });
    await s.loadFeedback();
    const sent: string[] = [];
    let done!: () => void;
    vi.spyOn(app.client, 'saveFeedback').mockImplementation((_t, _p, f) => { sent.push(JSON.stringify(f)); return new Promise((r) => (done = () => r({} as never))); });
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    const saving = s.saveFeedback();
    s.edit((fb, changes) => ({ fb: addNote(fb, 1, 'later'), changes }));
    done();
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(s.fb.dirty).toBe(true); // the note is on its way and not stored
    expect(sent[0]).not.toContain('later');
    expect(sent[1]).toContain('later');
    done();
    expect(await saving).toBe(true);
    expect(s.fb.dirty).toBe(false);
  });

  it('decisions made before the file has come are laid over it', async () => {
    const { app, s } = await session();
    vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [{ id: 'cut:a', rev: 'r', action: 'approve' }], notes: [{ t: 1, text: 'theirs' }], rev: 'a' });
    const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'b' });
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    await s.loadFeedback();
    expect(s.feedbackFile().decisions?.map((x) => x.id)).toEqual(['cut:a', d.id]);
    expect(s.feedbackFile().notes).toHaveLength(1);
    expect(await s.saveFeedback()).toBe(true);
    expect(save.mock.calls[0][3]).toBe('a');
  });

  it('asks nothing when the same was stored already by the page that closed', async () => {
    const { app, s } = await session();
    const { ApiError } = await import('../../src/lib/api');
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    read.mockResolvedValue({ ...s.feedbackFile(), rev: 'b' });
    vi.spyOn(app.client, 'saveFeedback').mockRejectedValue(new ApiError(409, { ok: false, data: { code: 'changed' }, error: { kind: 'locked', message: 'x', fix: 'y' } } as never));
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    expect(await s.saveFeedback()).toBe(true);
    expect(toast).not.toHaveBeenCalled();
    expect(s.saver.state).toBe('saved');
  });

  it('what a page could not store is joined with what others stored since, and Undo takes only that back', async () => {
    const { app, s } = await session();
    const { Session } = await import('../../src/lib/session.svelte');
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: addNote(fb, 2, 'mine'), changes }));
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [{ t: 1, text: 'newer' }], rev: 'b' });
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    const next = new Session('t', 'p', 'folder/t');
    await next.loadFeedback();
    expect(next.feedbackFile().notes?.map((n) => n.text)).toEqual(['newer', 'mine']);
    expect(next.fb.dirty).toBe(true); // it is stored next
    expect(toast).not.toHaveBeenCalled();
    next.undo();
    expect(next.feedbackFile().notes?.map((n) => n.text)).toEqual(['newer']);
  });

  it('when both changed the same choice, a person is asked', async () => {
    const { app, s } = await session();
    const { Session } = await import('../../src/lib/session.svelte');
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [{ id: d.id, rev: 'r1', action: 'approve' }], notes: [], rev: 'b' });
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    const next = new Session('t', 'p', 'folder/t');
    await next.loadFeedback();
    expect(next.fb.votes[d.id].action).toBe('approve');
    expect(toast.mock.calls[0][1]).toContain('not stored');
    // not answered: the next page asks again
    const third = new Session('t', 'p', 'folder/t');
    await third.loadFeedback();
    expect(toast).toHaveBeenCalledTimes(2);
    toast.mock.calls[1][3]!.run();
    expect(third.fb.votes[d.id].action).toBe('reject');
  });

  it('an undo made while the save is on its way counts, also when the page closes before the answer', async () => {
    const { app, s } = await session();
    const { Session } = await import('../../src/lib/session.svelte');
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    await s.loadFeedback();
    const save = vi.spyOn(app.client, 'saveFeedback').mockReturnValue(new Promise(() => {}));
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    const file = s.feedbackFile();
    void s.saveFeedback();
    await vi.waitFor(() => expect(save).toHaveBeenCalledOnce());
    s.undo();
    expect(s.fb.dirty).toBe(true); // the reject may be stored by now
    read.mockResolvedValue({ ...file, rev: 'b' }); // it was
    const next = new Session('t', 'p', 'folder/t');
    await next.loadFeedback();
    expect(next.fb.votes).toEqual({});
    expect(next.fb.dirty).toBe(true);
  });

  it('a choice that arrived without an answer and was taken back elsewhere stays taken back', async () => {
    const { app, s } = await session();
    const { Session } = await import('../../src/lib/session.svelte');
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    await s.loadFeedback();
    const save = vi.spyOn(app.client, 'saveFeedback').mockReturnValue(new Promise(() => {}));
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    void s.saveFeedback();
    await vi.waitFor(() => expect(save).toHaveBeenCalledOnce());
    // the server had it; then somebody else took it back
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'c', saves: [save.mock.calls[0][6]!, 'another'] });
    const next = new Session('t', 'p', 'folder/t');
    await next.loadFeedback();
    expect(next.fb.votes).toEqual({});
    expect(next.fb.dirty).toBe(false);
  });

  it('a read that fails later changes nothing about what is known', async () => {
    const { app, s } = await session();
    const { ApiError } = await import('../../src/lib/api');
    const there = { schema: 'rushes.feedback/1' as const, decisions: [{ id: d.id, rev: 'r1', action: 'reject' as const }], notes: [{ t: 1, text: 'one' }], rev: 'a' };
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue(there);
    await s.loadFeedback();
    read.mockRejectedValueOnce(new ApiError(500, null));
    await s.loadFeedback();
    const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'b' });
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes })); // taken back
    expect(await s.saveFeedback()).toBe(true);
    expect(save.mock.calls[0][2]).toMatchObject({ decisions: [], notes: [{ t: 1, text: 'one' }] });
  });

  it('nothing is sent while the file could not be read: an older server would lose what it has', async () => {
    const { app, s } = await session();
    const { ApiError } = await import('../../src/lib/api');
    const read = vi.spyOn(app.client, 'feedback').mockRejectedValue(new ApiError(500, null));
    const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'c' });
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    expect(await s.saveFeedback()).toBe(false);
    expect(save).not.toHaveBeenCalled();
    expect(s.saver.state).toBe('failed');
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [{ id: 'cut:a', rev: 'r', action: 'reject' }], notes: [], rev: 'b' });
    expect(await s.saveFeedback()).toBe(true);
    expect((save.mock.calls[0][2].decisions ?? []).map((x) => x.id)).toEqual(['cut:a', d.id]);
  });

  it('a file that was asked for before a save is an old one', async () => {
    const { app, s } = await session();
    const none = { schema: 'rushes.feedback/1' as const, decisions: [], notes: [], rev: 'a' };
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue(none);
    await s.loadFeedback();
    let late!: () => void;
    read.mockReturnValue(new Promise((r) => (late = () => r(none))));
    const slow = s.loadFeedback();
    vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'b' });
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    expect(await s.saveFeedback()).toBe(true);
    late();
    await slow;
    expect(s.fb.votes[d.id].action).toBe('reject');
  });

  it('two that save at the same time both keep what they decided, and their steps back', async () => {
    const { app, s } = await session();
    const { ApiError } = await import('../../src/lib/api');
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [{ id: 'cut:a', rev: 'r', action: 'reject' }], notes: [], rev: 'b' });
    const save = vi.spyOn(app.client, 'saveFeedback').mockImplementation(async (_t, _p, _f, rev) => {
      if (rev === 'b') return { rev: 'c' };
      throw new ApiError(409, { ok: false, data: { code: 'changed' }, error: { kind: 'locked', message: 'x', fix: 'y' } } as never);
    });
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    expect(await s.saveFeedback()).toBe(true);
    expect(save).toHaveBeenCalledTimes(2);
    expect(Object.keys(s.fb.votes).sort()).toEqual(['cut:a', d.id]);
    expect(toast).not.toHaveBeenCalled();
    s.undo();
    expect(Object.keys(s.fb.votes)).toEqual(['cut:a']);
  });

  it('a loaded file is the saved state: an edit and its undo leave it clean', async () => {
    const { app, s } = await session();
    vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [{ id: d.id, rev: 'r1', action: 'approve' }], notes: [{ t: 1, text: 'n' }] });
    await s.loadFeedback();
    expect(s.fb.dirty).toBe(false);
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    expect(s.fb.dirty).toBe(true);
    s.undo();
    expect(s.fb.dirty).toBe(false);
  });

  it('a reload keeps the unsaved edits, and Undo then goes back to what is saved', async () => {
    const { app, s } = await session();
    const { Session } = await import('../../src/lib/session.svelte');
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [] });
    await s.loadFeedback();
    const drag = { id: 'cut:67c7441daa', rev: 'r1', fb: { edges: { src0: 9.5 } }, label: 'Piece 3 starts earlier' };
    s.edit((fb, changes) => ({ fb, changes: [...changes, drag] }));
    const again = new Session('t', 'p', 'folder/t');
    await again.loadFeedback();
    expect(again.changes).toEqual([{ ...drag, stage: 'cut' }]);
    expect(again.fb.dirty).toBe(true);
    again.undo();
    expect(again.changes).toEqual([]);
    const undone = new Session('t', 'p', 'folder/t');
    await undone.loadFeedback();
    expect(undone.changes).toEqual([]);
    // another project's edits are left alone; a file changed since keeps both
    s.edit((fb, changes) => ({ fb, changes }));
    const other = new Session('t2', 'p', 'folder/t2');
    await other.loadFeedback();
    expect(other.changes).toEqual([]);
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [{ t: 1, text: 'from elsewhere' }] });
    const later = new Session('t', 'p', 'folder/t');
    await later.loadFeedback();
    expect(later.changes).toEqual([{ ...drag, stage: 'cut' }]);
    expect(later.feedbackFile().notes?.map((n) => n.text)).toEqual(['from elsewhere']);
  });

  it('preserves a delivered removal through local answer edits and syncs its Undo', async () => {
    const { app, s } = await session();
    const id = 'move:7a2f10c3d4';
    const removal = { id, action: 'reject' as const };
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [removal], notes: [] });
    s.edit(fb => ({ fb, changes: [{ id: 'style', answer: true, label: 'answer: Key lines only' }] }));
    await s.loadFeedback(id);
    expect(s.feedbackFile().decisions).toEqual([removal]);
    expect(s.feedbackFile().text).toContain('Key lines only');
    s.undo();
    expect(s.fb.dirty).toBe(false);
    expect(s.feedbackFile().decisions).toEqual([removal]);
    s.redo();
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [] });
    await s.loadFeedback(id);
    expect(s.feedbackFile().decisions).toEqual([]);
    expect(s.feedbackFile().text).toContain('Key lines only');
  });

  it('a save of a choice that somebody else changed too writes nothing, keeps yours, and Load theirs is one step', async () => {
    const { app, s } = await session();
    const { ApiError } = await import('../../src/lib/api');
    const theirs = { schema: 'rushes.feedback/1' as const, decisions: [{ id: d.id, rev: 'r1', action: 'approve' as const }], notes: [], rev: 'b' };
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    const save = vi.spyOn(app.client, 'saveFeedback').mockImplementation(async (_t, _p, _f, rev) => {
      if (rev === 'b') return { rev: 'c' };
      throw new ApiError(409, { ok: false, data: { code: 'changed' }, error: { kind: 'locked', message: 'x', fix: 'y' } } as never);
    });
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    read.mockResolvedValue(theirs);
    expect(await s.saveFeedback()).toBe(false);
    expect(save.mock.calls[0][3]).toBe('a');
    expect(s.fb.votes[d.id].action).toBe('reject');
    toast.mock.calls[0][3]!.run();
    await vi.waitFor(() => expect(s.fb.votes[d.id].action).toBe('approve'));
    expect(s.fb.dirty).toBe(false);
    s.undo();
    expect(s.fb.votes[d.id].action).toBe('reject');
    expect(await s.saveFeedback()).toBe(true);
  });
});

it('keeps earlier votes and notes through every step taken while the file was loading', async () => {
  const { app, s } = await session();
  const saved = { schema: 'rushes.feedback/1' as const, decisions: [{ id: 'cut:a', rev: 'r', action: 'approve' as const }], notes: [{ t: 1, text: 'Keep this laugh' }] };
  vi.spyOn(app.client, 'feedback').mockResolvedValue(saved);
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  const loading = s.loadFeedback();
  for (let i = 0; i < 20; i++) s.edit((fb, changes) => ({ fb: vote(fb, { ...d, id: 'cut:' + i }, 'reject'), changes }));
  s.undo();
  await loading;
  await s.saveFeedback();
  s.redo();
  expect(s.feedbackFile().notes).toEqual(saved.notes);
  for (let i = 20; i > 0; i--) {
    s.undo();
    expect(s.feedbackFile().decisions).toHaveLength(i);
  }
  await s.saveFeedback();
  expect(save.mock.lastCall?.[2]).toMatchObject(saved);
});

it('keeps pending feedback and messages in the project folder they came from', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  const { app } = await import('../../src/lib/app.svelte');
  vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [] });
  const a = new Session('interview', 'talking-head', 'first/interview');
  await a.loadFeedback();
  a.edit((fb, changes) => ({ fb: addNote(fb, 2, 'Private note'), changes }));
  a.draft = 'Private question';
  const b = new Session('interview', 'talking-head', 'second/interview');
  await b.loadFeedback();
  expect(b.feedbackFile().notes).toEqual([]);
  expect(b.fb.dirty).toBe(false);
  expect(b.draft).toBe('');
  expect(new Session('interview', 'talking-head', 'first/interview').draft).toBe(a.draft);
  a.saver.close();
});

it('restores a message together with its decision, time or storyboard part until cleared', async () => {
  const { Session } = await import('../../src/lib/session.svelte');
  for (let i = 0; i < 20; i++) {
    const open = () => new Session('clip' + i, 'talk', 'folder/clip' + i);
    const s = open();
    const point = { at: i / 2, ...(i % 3 === 0 ? { part: 'scene' } : i % 3 === 1 ? { id: 'cut:a', label: 'Pause' } : {}) };
    s.point = point;
    s.draft = 'Shorten this';
    const next = open();
    expect(next.draft).toBe(s.draft);
    expect(next.point).toEqual(point);
    next.point = null;
    expect(open().point).toBeNull();
    next.draft = '';
  }
});

it('leaves a draft without a known folder alone and says why', async () => {
  const { app } = await import('../../src/lib/app.svelte');
  const { Session } = await import('../../src/lib/session.svelte');
  const toast = vi.spyOn(app, 'toast').mockImplementation(() => {});
  localStorage.setItem('rushes.typed.old/p/message', JSON.stringify('Private text'));
  const s = new Session('old', 'p', 'folder/old');
  expect(s.draft).toBe('');
  expect(toast).toHaveBeenCalledWith('info', expect.stringContaining('folder'));
  expect(localStorage.getItem('rushes.typed.old/p/message')).toBeTruthy();
  localStorage.clear();
});

it('leaves conflicting votes alone and offers the local choice once without losing other notes', async () => {
  const { app, s } = await session();
  const toast = vi.spyOn(app, 'toast').mockImplementation(() => {});
  const notes = [{ t: 1, text: 'Keep this laugh' }];
  vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [{ id: d.id, rev: 'r1', action: 'approve' }], notes });
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  const loading = s.loadFeedback();
  s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
  await loading;
  await s.saveFeedback();
  expect(save).not.toHaveBeenCalled();
  expect(s.fb.votes[d.id].action).toBe('approve');
  expect(toast).toHaveBeenCalledOnce();
  toast.mock.calls[0][3]!.run();
  expect(s.feedbackFile().notes).toEqual(notes);
  expect(s.fb.votes[d.id].action).toBe('reject');
  s.saver.close();
});

it('allows local undo and redo offline but leaves the saved edit alone', async () => {
  const { app, s } = await session();
  s.edits.view = { undo: 'old', redo: 'later' } as never;
  const undo = vi.spyOn(s.edits, 'undo').mockResolvedValue(true);
  const redo = vi.spyOn(s.edits, 'redo').mockResolvedValue(true);
  app.lost = 'away';
  try {
    expect(s.canUndoAny).toBe(false);
    expect(s.canRedoAny).toBe(false);
    await s.undoAny();
    await s.redoAny();
    expect(undo).not.toHaveBeenCalled();
    expect(redo).not.toHaveBeenCalled();
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    await s.undoAny();
    expect(s.canRedoAny).toBe(true);
    await s.redoAny();
    expect(s.fb.votes[d.id].action).toBe('reject');
  } finally { app.lost = false; s.saver.close(); }
});

it('checks the folder again before a retry or a closing save, even with the same file version', async () => {
  const { app, s } = await session();
  vi.spyOn(app.client, 'feedback').mockResolvedValue({ rev: 'none', decisions: [], notes: [] });
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'b' });
  const notice = vi.spyOn(app, 'toast').mockImplementation(() => {});
  await s.loadFeedback();
  s.edit((fb, changes) => ({ fb: addNote(fb, 1, 'Private note'), changes }));
  app.back++;
  s.reconnectNow();
  for (const path of ['', ...Array.from({ length: 20 }, (_, i) => 'folder ' + i + '/t')]) {
    s.restore(path);
    s.saver.leave();
    expect(await s.saveFeedback()).toBe(false);
    expect(save).not.toHaveBeenCalled();
  }
  expect(notice).toHaveBeenCalledWith('info', expect.stringContaining('folder'));
  s.restore('folder/t');
  expect(await s.saveFeedback()).toBe(true);
  expect(save.mock.lastCall?.[2].notes).toEqual([{ t: 1, text: 'Private note' }]);
  s.saver.close();
});

it.each(['loading', 'reopening'])('brings back only the conflicting vote after %s and keeps later edits', async (when) => {
  const { app, s } = await session();
  const toast = vi.spyOn(app, 'toast').mockImplementation(() => {});
  const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ decisions: [], notes: [], rev: 'none' });
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'newest' });
  if (when === 'reopening') await s.loadFeedback();
  s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
  if (when === 'reopening') s.saver.close();
  const next = when === 'reopening' ? (await session()).s : s;
  read.mockResolvedValue({ decisions: [{ ...d, action: 'approve' }], notes: [], rev: 'first' });
  await next.loadFeedback();
  for (let i = 0; i < 20; i++) {
    next.edit((fb, changes) => ({ fb: addNote(vote(fb, { ...d, id: 'cut:' + i }, 'approve'), i, 'Note ' + i), changes }));
  }
  await next.saveFeedback();
  const latest = next.feedbackFile();
  toast.mock.calls[0][3]!.run();
  await next.saveFeedback();
  expect(save.mock.lastCall?.[3]).toBe('newest');
  expect(save.mock.lastCall?.[2]).toEqual({ ...latest, decisions: latest.decisions!.map(v => v.id === d.id ? { ...v, action: 'reject' } : v) });
  next.undo();
  expect(next.feedbackFile()).toEqual(latest);
  next.saver.close();
});

it('does not restore a vote over a later change to that same choice', async () => {
  const { app, s } = await session();
  const toast = vi.spyOn(app, 'toast').mockImplementation(() => {});
  vi.spyOn(app.client, 'feedback').mockResolvedValue({ decisions: [{ ...d, action: 'approve' }], rev: 'first' });
  s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
  await s.loadFeedback();
  s.edit((fb, changes) => ({ fb: vote(fb, d, 'approve'), changes }));
  toast.mock.calls[0][3]!.run();
  expect(s.fb.votes).toEqual({});
  expect(toast).toHaveBeenCalledTimes(2);
  s.saver.close();
});

it.each(['refresh', 'message', 'load theirs'])('ignores an older read from %s after a newer file arrives', async (source) => {
  const { app, s } = await session();
  const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ decisions: [], rev: 'a' });
  await s.loadFeedback();
  let finish!: () => void;
  read.mockReturnValueOnce(new Promise(resolve => { finish = () => resolve({ decisions: [], rev: 'a' }); }));
  const slow = source === 'load theirs' ? s.loadTheirs() : s.loadFeedback(source === 'message' ? d.id : undefined);
  read.mockResolvedValue({ decisions: [{ ...d, action: 'approve' }], rev: 'b' });
  await s.loadFeedback();
  finish();
  await slow;
  expect(s.fb.votes[d.id]?.action).toBe('approve');
});
