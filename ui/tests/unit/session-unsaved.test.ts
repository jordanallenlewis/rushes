import { afterEach, describe, expect, it, vi } from 'vitest';
import { withPart } from '../../src/lib/changes';
import { inOrder } from '../../src/lib/live.svelte';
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
  afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear(); });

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

  it('saves a later rejection on its own and Undo restores the earlier edit', async () => {
    const { s } = await session();
    for (const kind of ['caption', 'move', 'graphic:title', 'broll']) {
      for (const time of [0, 0.017, 1.433, 3, 9.98]) {
        const item = { ...d, id: `${kind}:0123456789` };
        const change = { ...item, label: 'Moved', fb: { time } };
        s.edit((fb) => ({ fb, changes: [change] }));
        s.edit((fb, changes) => ({ fb: vote(fb, item, 'reject'), changes }));
        expect(s.feedbackFile().decisions).toEqual([{ ...item, action: 'reject' }]);
        expect(s.changes).toHaveLength(0);
        const rejected = s.voted[item.id];
        s.undo();
        expect(s.feedbackFile().decisions).toMatchObject([{ ...item, action: 'change', time }]);
        s.redo();
        s.edit((fb) => ({ fb, changes: [change] }));
        expect(s.fb.votes[item.id]).toBeUndefined();
        s.undo();
        expect(s.voted[item.id]).toBe(rejected);
        s.redo();
      }
    }
  });

  it('changing only the duration keeps a newer chat correction, even after a reload', async () => {
    const { app, s } = await session();
    const item = { id: 'caption:0123456789', rev: 'r1', t: 1, stage: 'captions' };
    const text = 'Meet me on Thursday.';
    const said = 'Meet me on Friday.';
    vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [{ id: item.id, rev: item.rev, action: 'change', text }], notes: [] });
    await s.loadFeedback();
    const clock = vi.spyOn(Date, 'now').mockReturnValue(100);
    const chat = [{ id: item.id, label: said, asked: 50, fb: { text: said } }];
    const shown = (changes: typeof s.changes) => inOrder(chat, changes, {}, {})[0].fb;
    for (let i = 0; i < 20; i++) {
      const hold = 1.5 + i / 10;
      s.edit((fb, changes) => ({ fb, changes: withPart(changes, item, 'time', { hold }, 'Caption lasts longer') }));
      expect(shown(s.changes)).toEqual({ text: said, hold });
    }
    const { s: again } = await session();
    await again.loadFeedback();
    expect(shown(again.changes)).toEqual({ text: said, hold: 3.4 });
    clock.mockReturnValue(200);
    again.edit((fb, changes) => ({ fb, changes: withPart(changes, item, 'rest', { text: 'Saturday.' }, 'New words') }));
    expect(shown(again.changes)).toEqual({ text: 'Saturday.', hold: 3.4 });
  });

  it('orders the start with its anchor and each camera setting on its own', async () => {
    const { s } = await session();
    const id = 'move:0123456789';
    const clock = vi.spyOn(Date, 'now').mockReturnValue(10);
    const move = { time: 1, on: { take: 3 }, params: { centre: [0.5, 0.5], scale: 1.2 } };
    s.edit((fb) => ({ fb, changes: [{ id, label: '', fb: move }] }));
    const chat = [{ id, label: '', asked: 20, fb: { time: 2, on: { take: 4 }, params: { scale: 1.3 } } }];
    clock.mockReturnValue(30);
    s.edit((fb) => ({ fb, changes: [{ id, label: '', fb: { ...move, params: { ...move.params, centre: [0.6, 0.5] } } }] }));
    expect(inOrder(chat, s.changes, {}, {})[0].fb).toEqual({ time: 2, on: { take: 4 }, params: { scale: 1.3, centre: [0.6, 0.5] } });
  });

  it('keeps the order of saved timing, chat and restores across a reload', async () => {
    const { app, s } = await session();
    const id = 'move:0123456789';
    const removed = { ...d, id: 'removed:1234567890' };
    const clock = vi.spyOn(Date, 'now').mockReturnValue(10);
    const chat = [{ id, label: '', asked: 20, fb: { time: 1.5, hold: 1 } }];
    s.edit((fb) => ({ fb, changes: [{ id, label: 'Moved', fb: { time: 1 } }] }));
    clock.mockReturnValue(30);
    s.edit((fb, changes) => ({ fb: vote(fb, removed, 'reject'), changes }));
    clock.mockReturnValue(40);
    s.edit((fb) => ({ fb, changes: [{ id, label: 'Longer', fb: { time: 1, hold: 2 } }] }));
    vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'saved' });
    await s.saveFeedback();
    vi.spyOn(app.client, 'feedback').mockResolvedValue(s.feedbackFile());
    const { s: again } = await session();
    await again.loadFeedback();
    const shown = inOrder(chat, again.changes, again.fb.votes, again.voted);
    expect(shown).toMatchObject([{ id: removed.id, asked: 30 }, { id, fb: { time: 1.5, hold: 2 } }]);
    expect(again.fb.dirty).toBe(false);
    expect(again.canUndo).toBe(false);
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
    // also when it was asked for: a change asked for in the chat since then still shows over it
    expect(s.changes[0].asked).toBeGreaterThan(0);
    expect(again.changes).toEqual([{ ...drag, stage: 'cut', asked: s.changes[0].asked }]);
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
