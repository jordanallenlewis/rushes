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

describe('something is unsaved only while something differs from the file', () => {
  afterEach(() => { vi.restoreAllMocks(); localStorage.clear(); });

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

  it('offers what could not be stored when the project changed since, and lays nothing over it by itself', async () => {
    const { app, s } = await session();
    const { Session } = await import('../../src/lib/session.svelte');
    const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: addNote(fb, 2, 'mine'), changes }));
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [{ t: 1, text: 'newer' }], rev: 'b' });
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    const next = new Session('t', 'p');
    await next.loadFeedback();
    expect(next.feedbackFile().notes?.map((n) => n.text)).toEqual(['newer']);
    toast.mock.calls[0][3]!.run();
    expect(next.feedbackFile().notes?.map((n) => n.text)).toEqual(['mine']);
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
    // another project's edits, or a file changed since, are left alone
    s.edit((fb, changes) => ({ fb, changes }));
    const other = new Session('t2', 'p');
    await other.loadFeedback();
    expect(other.changes).toEqual([]);
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [{ t: 1, text: 'from elsewhere' }] });
    const later = new Session('t', 'p');
    await later.loadFeedback();
    expect(later.changes).toEqual([]);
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
