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

describe('Review autosave and conflict recovery', () => {
  afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); localStorage.clear(); sessionStorage.clear(); });

  it('debounces actions, retries with backoff and never saves two revisions at once', async () => {
    vi.useFakeTimers();
    const { app, s } = await session();
    vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], rev: 'a' });
    await s.loadFeedback();
    const save = vi.spyOn(app.client, 'saveFeedback')
      .mockRejectedValueOnce(new Error()).mockRejectedValueOnce(new Error()).mockRejectedValueOnce(new Error())
      .mockResolvedValue({ rev: 'b' });
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    await vi.advanceTimersByTimeAsync(300);
    s.edit((fb, changes) => ({ fb: addNote(fb, 1, 'later'), changes }));
    for (const [i, delay] of [400, 2000, 5000, 10000].entries()) {
      await vi.advanceTimersByTimeAsync(delay - 1);
      expect(save).toHaveBeenCalledTimes(i);
      await vi.advanceTimersByTimeAsync(1);
      expect(s.saveState).toBe(i === 3 ? 'Saved' : 'Not saved. Trying again…');
    }
    expect(s.fb.dirty).toBe(false);
    expect(save.mock.calls[3][2].notes).toEqual([{ t: 1, text: 'later' }]);
  });

  it('saves Undo during a slow write with the revision the write returns', async () => {
    vi.useFakeTimers();
    const { app, s } = await session();
    s.fbAvailable = true;
    let finish!: () => void;
    const save = vi.spyOn(app.client, 'saveFeedback')
      .mockImplementationOnce(() => new Promise(r => { finish = () => r({ rev: 'first' }); }))
      .mockResolvedValue({ rev: 'second' });
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    await vi.advanceTimersByTimeAsync(1400);
    expect(s.saveState).toBe('Saving…');
    s.undo();
    await vi.advanceTimersByTimeAsync(1000);
    expect(save).toHaveBeenCalledTimes(1);
    finish();
    await vi.advanceTimersByTimeAsync(400);
    expect(save).toHaveBeenLastCalledWith('t', 'p', expect.objectContaining({ decisions: [] }), 'first');
    expect(s.saveState).toBe('Saved');
  });

  it('sends the last decision on close before the timer runs', async () => {
    const { app, s } = await session();
    const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'saved' });
    s.fbAvailable = true;
    s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
    s.close();
    expect(save).toHaveBeenCalledOnce();
  });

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
    // another project's edits, or a file changed since, are left alone
    s.edit((fb, changes) => ({ fb, changes }));
    const other = new Session('t2', 'p');
    await other.loadFeedback();
    expect(other.changes).toEqual([]);
    read.mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [{ t: 1, text: 'from elsewhere' }] });
    const later = new Session('t', 'p');
    await later.loadFeedback();
    expect(later.changes).toEqual([{ ...drag, stage: 'cut' }]);
    expect(later.conflict).toBe(true);
    await later.loadTheirs();
    expect(later.changes).toEqual([]);
    expect(later.fb.notes[0].text).toBe('from elsewhere');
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

describe('saved edits', () => {
  afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); localStorage.clear(); });

  it('does not requeue or rewrite a removal after the cut changed', async () => {
    vi.useFakeTimers();
    const { app, s } = await session();
    const entry = { id: 'cut:1234567890', rev: '12345678', action: 'change' as const, sid: 0 };
    vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [entry], applied: [entry.id], notes: [] });
    await s.loadFeedback();
    expect(s.proposed).toBe(0);
    s.edit((fb, changes) => ({ fb: addNote(fb, 1, 'quieter'), changes }));
    expect(s.feedbackFile().decisions).toEqual([entry]);
    expect(s.feedbackFile().notes).toHaveLength(1);
  });

  it('keeps private drafts inside the library where they were typed', async () => {
    vi.useFakeTimers();
    const { app } = await session();
    const client = app.client;
    const old = client.libraryId;
    try {
      client.libraryId = 'first';
      const { s } = await session();
      s.draft = 'private';
      s.noteDraft('private note', 4);
      s.edits.type('description', 'private description');
      s.edit((fb, changes) => ({ fb: vote(fb, d, 'reject'), changes }));
      vi.spyOn(client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [] });
      client.libraryId = 'second';
      const { s: other } = await session();
      await other.loadFeedback();
      expect([other.draft, other.note, other.edits.text, other.fb.votes]).toEqual(['', null, {}, {}]);
      client.libraryId = 'first';
      const { s: again } = await session();
      expect([again.draft, again.note?.text, again.edits.text.description]).toEqual(['private', 'private note', 'private description']);
    } finally { client.libraryId = old; }
  });

  it('Keep replaces a pending rejection of the same move in one undo step', async () => {
    const { s } = await session();
    const move = { id: 'move:abcd123456', rev: '12345678' };
    s.edit(fb => ({ fb, changes: [{ ...move, action: 'reject', label: 'No zoom' }] }), move.id);
    s.edit((fb, changes) => ({ fb: vote(fb, move, 'approve'), changes }), move.id);
    expect(s.feedbackFile().decisions).toEqual([{ ...move, action: 'approve' }]);
    expect(s.proposed).toBe(0);
    s.undo();
    expect(s.feedbackFile().decisions?.[0].action).toBe('reject');
  });

  it('Remove part replaces a sentence cut and Undo restores the sentence cut', async () => {
    const { s } = await session();
    const cut = { id: 'cut:abcd123456', rev: '12345678' };
    s.edit(fb => ({ fb, changes: [{ ...cut, fb: { sid: 0 }, label: 'Remove the first sentence' }] }), cut.id);
    s.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }), cut.id);
    expect(s.feedbackFile().decisions).toEqual([{ ...cut, action: 'reject' }]);
    expect(s.proposed).toBe(1);
    s.undo();
    expect(s.feedbackFile().decisions).toMatchObject([{ ...cut, action: 'change', sid: 0 }]);
  });

  it.each(['approve', 'reject'] as const)('a music vote of %s replaces the saved track choice', async action => {
    const { app, s } = await session();
    const music = { id: 'music:abcd123456', rev: '12345678' };
    const profile = { 'sound.music': 'warm-keys', 'captions.position': 0.8 };
    vi.spyOn(app.client, 'feedback').mockResolvedValue({ schema: 'rushes.feedback/1', decisions: [], notes: [], profile });
    await s.loadFeedback();
    s.edit((fb, changes) => ({ fb: vote(fb, music, action), changes }), music.id);
    expect(s.feedbackFile().profile).toEqual({ 'captions.position': 0.8 });
    expect(s.feedbackFile().decisions).toEqual([{ ...music, action }]);
    s.undo();
    expect(s.feedbackFile().profile).toEqual(profile);
    s.redo();
    expect(s.feedbackFile().profile).toEqual({ 'captions.position': 0.8 });
  });

  it('choosing a track replaces the earlier music vote without clearing other sounds', async () => {
    const { s } = await session();
    const music = { id: 'music:abcd123456', rev: '12345678' };
    const effect = { id: 'sfx:abcd123456', rev: '12345678' };
    s.edit(fb => ({ fb: vote(vote(fb, music, 'reject'), effect, 'reject'), changes: [] }));
    const track = { id: 'profile:sound.music', profile: { 'sound.music': 'warm-keys' }, label: 'Warm keys' };
    s.edit(fb => ({ fb, changes: [track] }), music.id);
    expect(s.feedbackFile().decisions).toEqual([{ ...effect, action: 'reject' }]);
    s.undo();
    expect(s.feedbackFile().decisions).toHaveLength(2);
  });
});
