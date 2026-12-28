import { afterEach, describe, expect, it, vi } from 'vitest';
import { keepWaiting, readWaiting } from '../../src/lib/conversation';
import { app } from '../../src/lib/app.svelte';
import { bringKept, clashes, dropKept, rebase, takeKept, watchTab, writeKept } from '../../src/lib/kept';
import { addNote, vote, type Decision } from '../../src/lib/reviewModel';
import { Session } from '../../src/lib/session.svelte';
import type { Feedback } from '../../src/lib/types';

const cut = { id: 'cut:67c7441daa', rev: 'r1' } as Decision;
const caption = { id: 'caption:4a7c19e2b0', rev: 'r2' } as Decision;
const file = (more: Partial<Feedback> = {}): Feedback => ({ schema: 'rushes.feedback/1', decisions: [], notes: [], ...more });
const serve = (f: Feedback) => vi.spyOn(app.client, 'feedback').mockResolvedValue(f);
/** What a new tab finds: the browser's storage, none of the old tab's. */
const closeTab = (...open: Session[]) => { for (const s of open) s.hold(false); sessionStorage.clear(); };
/** The first tab again: in one page of tests the name it had looks as if another tab used it. */
const backTo = (tab: string) => { localStorage.removeItem(`rushes.tab.${tab}`); sessionStorage.setItem('rushes.tab', tab); };
const kept = () => Object.keys(localStorage).filter((k) => k.startsWith('rushes.unsaved.'));
async function open(take = 't') { const s = new Session(take, 'p'); await s.loadFeedback(); return s; }
const asks = (s: Session) => { const e = { preventDefault: vi.fn() }; s.leaving(e); return e.preventDefault.mock.calls.length > 0; };

afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); sessionStorage.clear(); localStorage.clear(); });

describe('what was decided in Review and not saved', () => {
  it('is there in a new tab after the old one was closed, and Undo goes back to what is saved', async () => {
    serve(file());
    const s = await open();
    s.edit((fb, changes) => ({ fb: addNote(vote(fb, cut, 'reject'), 3, 'shorter here'), changes }));
    closeTab(s);
    const again = await open();
    expect(again.fb.votes[cut.id].action).toBe('reject');
    expect(again.fb.notes).toEqual([{ t: 3, text: 'shorter here' }]);
    expect(again.fb.dirty).toBe(true);
    again.undo();
    expect(again.fb.dirty).toBe(false);
  });

  it('is gone once it is saved, or taken back', async () => {
    serve(file());
    vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'b' } as never);
    const s = await open();
    s.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    await s.saveFeedback();
    expect(kept()).toEqual([]);
    s.edit((fb, changes) => ({ fb: vote(fb, caption, 'reject'), changes }));
    s.undo();
    expect(kept()).toEqual([]);
  });

  it('comes back beside what somebody else saved meanwhile', async () => {
    serve(file({ notes: [{ t: 1, text: 'old' }] }));
    const s = await open();
    s.edit((fb, changes) => ({ fb: addNote(vote(fb, cut, 'reject'), 3, 'mine'), changes }));
    closeTab(s);
    serve(file({ decisions: [{ id: caption.id, rev: 'r2', action: 'approve' }], notes: [{ t: 2, text: 'theirs' }] }));
    const again = await open();
    expect(Object.fromEntries(Object.entries(again.fb.votes).map(([k, v]) => [k, v.action]))).toEqual({ [cut.id]: 'reject', [caption.id]: 'approve' });
    expect(again.fb.notes.map((n) => n.text)).toEqual(['theirs', 'mine']); // they took "old" out
  });

  it('leaves out a choice about a part that a new video no longer has, says so, and the rest can be saved', async () => {
    serve(file());
    const s = await open();
    s.edit((fb, changes) => ({ fb: addNote(vote(vote(fb, cut, 'reject'), caption, 'reject'), 3, 'mine'), changes }));
    closeTab(s);
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    const again = await open();
    again.checkBack(new Set([caption.id]));
    expect(Object.keys(again.fb.votes)).toEqual([caption.id]);
    expect(again.fb.notes).toHaveLength(1);
    expect(toast.mock.calls[0][1]).toBe('One choice you had not saved was about a part that is no longer in the video.');
    again.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes })); // only what came back is checked
    again.checkBack(new Set([caption.id]));
    expect(again.fb.votes[cut.id]).toBeDefined();
  });

  it('says nothing when it was saved in the meantime by another tab', async () => {
    serve(file());
    const s = await open();
    s.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    closeTab(s);
    serve(file({ decisions: [{ id: cut.id, rev: 'r1', action: 'reject' }] }));
    const again = await open();
    expect(again.fb.dirty).toBe(false);
    expect(again.canUndo).toBe(false);
    expect(kept()).toEqual([]);
  });

  it('two tabs lose nothing of each other, and a third that only looks takes nothing from an open one', async () => {
    serve(file());
    const a = await open();
    a.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    const first = sessionStorage.getItem('rushes.tab')!;
    sessionStorage.clear(); // a second tab, while the first is open
    const b = await open();
    expect(b.fb.dirty).toBe(false);
    b.edit((fb, changes) => ({ fb: vote(fb, caption, 'reject'), changes }));
    closeTab(b);
    backTo(first);
    closeTab(a);
    expect(Object.keys((await open()).fb.votes).sort()).toEqual([caption.id, cut.id]);
  });

  it('what one tab took back does not come back from another that was open beside it', async () => {
    serve(file());
    const a = await open();
    a.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    const first = sessionStorage.getItem('rushes.tab')!;
    sessionStorage.clear();
    closeTab(await open()); // opened, looked, closed
    backTo(first);
    a.undo();
    closeTab(a);
    expect((await open()).fb.dirty).toBe(false);
  });

  it.each(['reload', 'new tab'])('recovers a crashed tab on immediate %s', async (how) => {
    serve(file());
    // The page died before pagehide. Both its data and its last heartbeat are fresh.
    const now = Date.now();
    localStorage.setItem('rushes.tab.lost', String(now));
    if (how === 'reload') {
      sessionStorage.setItem('rushes.tab', 'lost');
      vi.stubGlobal('performance', { getEntriesByType: () => [{ type: 'reload' }] });
    }
    const draft = { base: JSON.stringify(file()), file: file({ decisions: [{ id: cut.id, action: 'reject' }] }) };
    for (const [part, value] of Object.entries({ unsaved: [draft], typing: { message: 'unfinished' } })) {
      localStorage.setItem(`rushes.${part}.t/p#lost`, JSON.stringify({ at: now, seen: now, open: true, value }));
    }
    const stop = await watchTab();
    try {
      if (how === 'reload') expect(sessionStorage.getItem('rushes.tab')).toBe('lost');
      const s = await open();
      expect(s.fb.votes[cut.id]?.action).toBe('reject');
      expect(s.draft).toBe('unfinished');
      expect(s.fb.dirty).toBe(true);
    } finally { stop(); vi.unstubAllGlobals(); }
  });

  it('leaves the work of a tab that answers alone', async () => {
    serve(file());
    const a = await open();
    a.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    const key = `rushes.tab.${sessionStorage.getItem('rushes.tab')}`;
    sessionStorage.clear();
    const checking = watchTab();
    localStorage.setItem(key, String(Date.now() + 1));
    const stop = await checking;
    try { expect((await open()).fb.dirty).toBe(false); } finally { stop(); }
  });

  it('recovers an undecided message without sending it or replaying the other tab’s queue', () => {
    const undecided = { text: 'Could you cut this?', point: { at: 3 } };
    keepWaiting('t', 'p', { queue: [{ text: 'shorter', mode: 'change', point: null }], undecided });
    closeTab(new Session('t', 'p'));
    expect(readWaiting('t', 'p')).toEqual({ queue: [], undecided });
  });

  it('recovers a draft left by the previous version only once', async () => {
    serve(file());
    const key = 'rushes.unsaved.t.p';
    sessionStorage.setItem(key, JSON.stringify({ base: JSON.stringify(file()), file: file({ notes: [{ t: 3, text: 'old' }] }) }));
    const s = await open();
    expect(s.fb.notes).toEqual([{ t: 3, text: 'old' }]);
    s.undo();
    expect((await open()).fb.notes).toEqual([]);
  });

  it('warns when closed tabs disagree on a choice', async () => {
    serve(file());
    const a = await open();
    a.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    const first = sessionStorage.getItem('rushes.tab')!;
    sessionStorage.clear();
    const b = await open();
    b.edit((fb, changes) => ({ fb: vote(fb, cut, 'approve'), changes }));
    closeTab(b);
    backTo(first);
    closeTab(a);
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    const again = await open();
    expect(toast).toHaveBeenCalledWith('info', expect.stringContaining('tabs'));
    expect(again.fb.votes[cut.id].action).toBe('approve');
    again.undo();
    expect(again.fb.votes[cut.id].action).toBe('reject');
  });

  it('does not erase the only copy if the browser cannot store the recovered draft', async () => {
    serve(file());
    const a = await open();
    a.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    closeTab(a);
    const full = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full'); });
    await open();
    full.mockRestore();
    sessionStorage.clear();
    expect((await open()).fb.votes[cut.id]?.action).toBe('reject');
  });

  it('a tab that ended without a word is taken over after a while', async () => {
    vi.useFakeTimers();
    serve(file());
    const a = await open();
    a.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    sessionStorage.clear();
    vi.setSystemTime(Date.now() + 6 * 60 * 1000);
    expect((await open()).fb.votes[cut.id].action).toBe('reject');
  });

  it('something chosen before the file was read, or when it could not be, does not replace what was kept', async () => {
    serve(file());
    const s = await open();
    s.edit((fb, changes) => ({ fb: vote(vote(fb, cut, 'reject'), caption, 'reject'), changes }));
    const slow = new Session('t', 'p'); // reloaded: the answer is not here yet
    slow.edit((fb, changes) => ({ fb: addNote(fb, 0, 'quick'), changes }));
    await slow.loadFeedback();
    expect([Object.keys(slow.fb.votes).length, slow.fb.notes.length]).toEqual([2, 1]);
    vi.spyOn(app.client, 'feedback').mockRejectedValue(new Error('away'));
    const cannot = new Session('t', 'p');
    await cannot.loadFeedback();
    cannot.edit((fb, changes) => ({ fb: addNote(fb, 1, 'more'), changes }));
    serve(file());
    const last = await open();
    expect([Object.keys(last.fb.votes).length, last.fb.notes.map((n) => n.text)]).toEqual([2, ['quick', 'more']]);
  });

  it('says so when somebody else saved another answer to the same choice', async () => {
    serve(file());
    const s = await open();
    s.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    closeTab(s);
    serve(file({ decisions: [{ id: cut.id, rev: 'r1', action: 'approve', note: 'keep it' }] }));
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    const again = await open();
    expect(again.fb.votes[cut.id].action).toBe('reject');
    expect(toast.mock.calls[0][1]).toContain('Somebody else saved another answer to one of your unsaved choices.');
    again.undo();
    expect(again.fb.votes[cut.id]).toMatchObject({ action: 'approve', note: 'keep it' });
  });
});

describe('words in a box that were not sent', () => {
  it('a half typed note and message come back in a new tab, with what they are about', async () => {
    const s = new Session('t', 'p');
    s.note = { at: 4.2, text: 'the dog is' };
    s.draft = 'could you make the';
    s.point = { at: 7, id: cut.id, label: 'Piece 3' };
    s.keepTyping();
    closeTab(s);
    const again = new Session('t', 'p');
    expect([again.note, again.draft, again.point]).toEqual([{ at: 4.2, text: 'the dog is' }, 'could you make the', { at: 7, id: cut.id, label: 'Piece 3' }]);
    expect(new Session('other', 'p').note).toBeNull();
    again.note = null;
    again.draft = '';
    again.keepTyping();
    expect(new Session('t', 'p').draft).toBe('');
  });
});

describe('leaving the page', () => {
  it('asks while something is not saved or not sent, and only then', async () => {
    serve(file());
    const s = await open();
    expect(asks(s)).toBe(false);
    s.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    expect(asks(s)).toBe(true);
    s.undo();
    expect(asks(s)).toBe(false);
    s.draft = 'make it';
    expect(asks(s)).toBe(true);
    s.draft = '  ';
    s.note = { at: 1, text: 'x' };
    expect(asks(s)).toBe(true);
    s.note = null;
    s.unsent = 1;
    expect(asks(s)).toBe(true);
    s.unsent = 0;
    expect(asks(s)).toBe(false);
  });

  it('a caption that was being corrected when the tab ended comes back as a change', async () => {
    serve(file());
    const s = await open();
    s.caption = { of: { id: caption.id, rev: 'r2', text: 'Old words', t0: 4, t1: 5 }, text: 'New words' };
    s.keepTyping();
    closeTab(s);
    const again = await open();
    expect(again.changes[0]).toMatchObject({ id: caption.id, fb: { text: 'New words' } });
    expect(again.caption).toBeNull();
  });

  it('keeps caption corrections from both tabs when neither page could finish editing', async () => {
    serve(file());
    const a = new Session('t', 'p');
    const of = { id: caption.id, rev: 'r2', text: 'Old', t0: 4, t1: 5 };
    a.caption = { of, text: 'First correction' };
    a.keepTyping();
    sessionStorage.clear();
    const b = new Session('t', 'p');
    b.caption = { of: { ...of, id: 'caption:0000000001' }, text: 'Second correction' };
    b.keepTyping();
    sessionStorage.clear();
    const stop = await watchTab();
    try {
      const again = await open();
      expect(again.changes.map(c => c.fb?.text).sort()).toEqual(['First correction', 'Second correction']);
    } finally { stop(); }
  });

  it('an emptied caption, and one the video no longer has, never keep the rest from being saved', async () => {
    serve(file());
    const s = await open();
    const of = { id: caption.id, rev: 'r2', text: 'Old words', t0: 4, t1: 5 };
    s.caption = { of, text: ' ' };
    s.keepTyping();
    closeTab(s);
    const empty = await open();
    expect(empty.changes).toEqual([]);
    empty.caption = { of, text: 'New words' };
    empty.keepTyping();
    closeTab(empty);
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined);
    const other = await open();
    other.checkBack(new Set());
    expect(other.changes).toEqual([]);
    expect(toast).toHaveBeenCalledOnce();
  });

  it('a save that ends after the project was left leaves what is kept alone', async () => {
    serve(file());
    let done!: () => void;
    vi.spyOn(app.client, 'saveFeedback').mockImplementation(() => new Promise((r) => (done = () => r({ rev: 'b' } as never))));
    const s = await open();
    s.edit((fb, changes) => ({ fb: vote(fb, cut, 'reject'), changes }));
    const saving = s.saveFeedback();
    s.close();
    const back = await open();
    back.edit((fb, changes) => ({ fb: vote(fb, caption, 'reject'), changes }));
    done();
    await saving;
    closeTab(back);
    expect(Object.keys((await open()).fb.votes)).toHaveLength(2);
  });

  it('a field that adds its words when it is left does it first', async () => {
    serve(file());
    const s = await open();
    s.finish.add(() => s.edit((fb, changes) => ({ fb, changes: [...changes, { id: caption.id, rev: 'r2', fb: { text: 'New words' }, label: 'x' }] })));
    expect(asks(s)).toBe(true);
    closeTab(s);
    expect((await open()).changes[0].fb).toEqual({ text: 'New words' });
  });
});

describe('the storage', () => {
  it('forgets after a month, drops what a deleted project had, and survives a browser that keeps nothing', () => {
    vi.useFakeTimers();
    writeKept('typing', 't', 'p', { message: 'x' });
    vi.setSystemTime(Date.now() + 31 * 24 * 60 * 60 * 1000);
    expect(takeKept('typing', 't', 'p')).toEqual([]);
    writeKept('typing', 't', 'p', { message: 'x' });
    dropKept('t', 'p');
    expect(takeKept('typing', 't', 'p')).toEqual([]);
    bringKept('t', 'p'); // Undo
    expect(takeKept('typing', 't', 'p')).toEqual([{ message: 'x' }]);
    dropKept('t', 'p');
    for (const bad of ['{', '3', 'null', '{"at":"x"}']) {
      localStorage.setItem('rushes.typing.t/p#x', bad);
      expect(takeKept('typing', 't', 'p')).toEqual([]);
      localStorage.setItem('rushes.typing.t/p#x', bad);
      expect(new Session('t', 'p').draft).toBe('');
    }
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full'); });
    expect(() => writeKept('typing', 't', 'p', { message: 'x' })).not.toThrow();
  });

  it('two sides of one file: each keeps its own, and of one decision the unsaved answer counts', () => {
    const base = file({ decisions: [{ id: 'a', action: 'approve' }, { id: 'b', action: 'approve' }], text: 'one\ntwo', profile: { x: 1, y: 1 } });
    const mine = file({ decisions: [{ id: 'a', action: 'reject' }], text: 'one\ntwo\nmine', profile: { x: 2, y: 1 } });
    const now = file({ decisions: [{ id: 'a', action: 'change' }, { id: 'b', action: 'approve' }, { id: 'c', action: 'reject' }], text: 'two\ntheirs', profile: { x: 1, y: 3 } });
    expect(clashes(base, mine, now)).toBe(1);
    const noted = file({ decisions: [{ id: 'c', action: 'reject', note: 'because' }] });
    expect(rebase(file(), file({ decisions: [{ id: 'c', action: 'reject' }] }), noted)).toEqual(noted); // the same answer: theirs says why
    expect(clashes(file(), file({ decisions: [{ id: 'c', action: 'reject' }] }), noted)).toBe(0);
    expect(clashes(file(), file({ profile: { x: 1 } }), file({ profile: { x: 2 } }))).toBe(1);
    expect(clashes(base, file(), file({ decisions: [{ id: 'a', action: 'reject' }, { id: 'b', action: 'approve' }], profile: { x: 1, y: 1 } }))).toBe(1);
    expect(rebase(base, mine, now)).toEqual(file({
      decisions: [{ id: 'a', action: 'reject' }, { id: 'c', action: 'reject' }], text: 'two\ntheirs\nmine', profile: { x: 2, y: 3 },
    }));
  });
});
