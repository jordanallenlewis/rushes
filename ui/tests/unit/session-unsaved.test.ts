import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Decision } from '../../src/lib/reviewModel';
import { addNote, vote } from '../../src/lib/reviewModel';

// #457: "unsaved" comes from what is pending, compared with the feedback file last loaded or saved, not from a flag
// that every edit, undo and redo sets.
const d = { id: 'graphic:lower-third:4a7c19e2b0', rev: 'r1' } as Decision;

async function session() {
  const { app } = await import('../../src/lib/app.svelte');
  const { Session } = await import('../../src/lib/session.svelte');
  return { app, s: new Session('t', 'p') };
}

describe('Save feedback is unsaved only while something differs from the file', () => {
  afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear(); localStorage.clear(); });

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

  it('an edit made while the save is on its way stays unsaved', async () => {
    const { app, s } = await session();
    let done!: () => void;
    vi.spyOn(app.client, 'saveFeedback').mockImplementation(() => new Promise((r) => (done = () => r({} as never))));
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    const saving = s.saveFeedback();
    s.edit((fb, changes) => ({ fb: addNote(fb, 1, 'later'), changes }));
    done();
    expect(await saving).toBe(true);
    expect(s.fb.dirty).toBe(true);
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
    const again = new Session('t', 'p');
    await again.loadFeedback();
    expect(again.changes).toEqual([{ ...drag, stage: 'cut' }]);
    expect(again.fb.dirty).toBe(true);
    again.undo();
    expect(again.changes).toEqual([]);
    const undone = new Session('t', 'p');
    await undone.loadFeedback();
    expect(undone.changes).toEqual([]);
    // another project's edits are left alone; a file that somebody saved since keeps its own and gets these beside it
    s.edit((fb, changes) => ({ fb, changes }));
    const other = new Session('t2', 'p');
    await other.loadFeedback();
    expect(other.changes).toEqual([]);
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [{ t: 1, text: 'from elsewhere' }] });
    const later = new Session('t', 'p');
    await later.loadFeedback();
    expect(later.changes).toEqual([{ ...drag, stage: 'cut' }]);
    expect(later.fb.notes).toEqual([{ t: 1, text: 'from elsewhere' }]);
    later.undo();
    expect(later.changes).toEqual([]);
    expect(later.fb.notes).toEqual([{ t: 1, text: 'from elsewhere' }]);
  });

  it('a late reply from before a typed change cannot bring the applied proposal back', async () => {
    const { app, s } = await session();
    const file = { schema: 'rushes.feedback/1' as const, decisions: [], notes: [] };
    let finish!: () => void;
    vi.spyOn(app.client, 'feedback')
      .mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve({ ...file, profile: { 'captions.position': 0.2 } }); }))
      .mockResolvedValue(file);
    const opening = s.loadFeedback();
    await s.loadFeedback();
    finish();
    await opening;
    expect(s.changes).toEqual([]);
  });

  it('a typed change that arrives before the first reply still recovers unsaved work', async () => {
    const { app, s } = await session();
    const file = { schema: 'rushes.feedback/1' as const, decisions: [], notes: [] };
    vi.spyOn(app.client, 'feedback').mockResolvedValue(file);
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: addNote(fb, 2, 'Keep this part.'), changes }));
    const { s: reopened } = await session();
    await reopened.loadFeedback(d.id);
    expect(reopened.fb.notes).toEqual([{ t: 2, text: 'Keep this part.' }]);
  });

  it('a late reply cannot restore proposals removed by a successful save', async () => {
    const { app, s } = await session();
    const file = { schema: 'rushes.feedback/1' as const, profile: { 'captions.position': 0.2 }, rev: 'a' };
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue(file);
    vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'b' });
    await s.loadFeedback();
    let finish!: () => void;
    read.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(file); }));
    const slow = s.loadFeedback();
    await s.dropApplied([], [{ source: 'profile', path: 'profile.captions.position', op: 'set', value: 0.2 }]);
    finish();
    await slow;
    expect(s.changes).toEqual([]);
    expect(s.fb.dirty).toBe(false);
  });

  it.each([undefined, d.id])('drops an applied proposal but keeps unsaved notes (selection %s)', async (selected) => {
    const { app, s } = await session();
    const file = { schema: 'rushes.feedback/1' as const, decisions: [], notes: [] };
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ ...file, profile: { 'captions.position': 0.2 } });
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: addNote(fb, 2, 'Keep this part.'), changes }));
    s.edit((fb, changes) => ({ fb: addNote(fb, 3, 'Start here.'), changes }));
    read.mockResolvedValue(file);
    await s.loadFeedback(selected);
    expect(s.changes).toEqual([]);
    expect(s.fb.notes).toHaveLength(2);
    s.undo();
    expect(s.changes).toEqual([]);
    expect(s.fb.notes).toEqual([{ t: 2, text: 'Keep this part.' }]);
    s.undo();
    expect(s.changes).toEqual([]);
    expect(s.fb.dirty).toBe(false);
    s.redo();
    expect(s.feedbackFile().profile).toBeUndefined();
    expect(s.fb.notes).toHaveLength(1);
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

  it('a save that somebody else was ahead of writes nothing, keeps yours, and Load theirs is one step', async () => {
    const { app, s } = await session();
    const { ApiError } = await import('../../src/lib/api');
    const theirs = { schema: 'rushes.feedback/1' as const, decisions: [], notes: [{ t: 1, text: 'theirs' }], rev: 'b' };
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    const save = vi.spyOn(app.client, 'saveFeedback').mockImplementation(async (_t, _p, _f, rev) => {
      if (rev === 'b') return { rev: 'c' };
      throw new ApiError(409, { ok: false, data: { code: 'changed' }, error: { kind: 'locked', message: 'x', fix: 'y' } } as never);
    });
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: addNote(fb, 2, 'mine'), changes }));
    expect(await s.saveFeedback()).toBe(false);
    expect(save.mock.calls[0][3]).toBe('a');
    expect(s.feedbackFile().notes?.[0].text).toBe('mine');
    read.mockResolvedValue(theirs);
    toast.mock.calls[0][3]!.run();
    await vi.waitFor(() => expect(s.feedbackFile().notes?.[0].text).toBe('theirs'));
    expect(s.fb.dirty).toBe(false);
    s.undo();
    expect(s.feedbackFile().notes?.[0].text).toBe('mine');
    expect(await s.saveFeedback()).toBe(true);
  });
});
