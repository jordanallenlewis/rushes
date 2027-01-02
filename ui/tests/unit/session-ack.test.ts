import { afterEach, expect, it, vi } from 'vitest';
import { app } from '../../src/lib/app.svelte';
import { subtitleChange } from '../../src/lib/changes';
import type { Waiting } from '../../src/lib/livePlan';
import { addNote, vote } from '../../src/lib/reviewModel';
import { Session } from '../../src/lib/session.svelte';
import type { FeedbackApplied } from '../../src/lib/types';

afterEach(() => { vi.restoreAllMocks(); localStorage.clear(); });

const position = 'captions.position';
const setting = (key: string, value: unknown) => ({ source: 'profile', path: 'profile.' + key, op: 'set', value });
const band = (value: number) => ({ id: 'profile:' + position, label: 'Move captions', profile: { [position]: value } });
const result = (changes: FeedbackApplied['changes']): FeedbackApplied =>
  ({ applied: [], conflicts: [], warnings: [], changes, edits_changed: true, next: null });

it('keeps a later caption position and its undo and redo steps when Apply takes time', async () => {
  const s = new Session('t', 'p');
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'a' });
  s.edit(fb => ({ fb, changes: [band(0.7)] }));
  await s.saveFeedback();
  s.sent = s.changes;
  s.edit(fb => ({ fb, changes: [band(0.8)] }));
  s.edit((fb, changes) => ({ fb: addNote(fb, 2, 'Later'), changes }));
  await s.undoAny();
  await s.written(result([setting(position, 0.7)]));
  expect(s.changes).toEqual([band(0.8)]);
  expect(s.fb.dirty).toBe(true);
  expect(s.canRedo).toBe(true);
  expect(save.mock.calls.at(-1)![2].profile).toBeUndefined();
  await s.redoAny();
  expect(s.fb.notes).toEqual([{ t: 2, text: 'Later' }]);
  await s.undoAny();
  expect(s.changes).toEqual([band(0.8)]);
  await s.undoAny();
  expect(s.changes).toEqual([]);
  expect(s.fb.dirty).toBe(false);
  expect(s.canUndo).toBe(false);
  await s.redoAny();
  expect(s.changes).toEqual([band(0.8)]);
});

it('an older Apply cannot retire a fresh move back to the same position', async () => {
  const s = new Session('t', 'p');
  vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  const move = (v: number) => s.edit(fb => ({ fb, changes: [band(v)] }));
  move(0.7);
  await s.saveFeedback();
  const first = s.changes;
  move(0.8);
  await s.saveFeedback();
  const second = s.changes;
  move(0.7);
  await s.written(result([setting(position, 0.8)]), second);
  await s.written(result([setting(position, 0.7)]), first);
  expect(s.changes).toEqual([band(0.7)]);
  expect(s.fb.dirty).toBe(true);
  s.undo();
  expect(s.changes).toEqual([]);
  expect(s.canUndo).toBe(false);
  s.redo();
  expect(s.changes).toEqual([band(0.7)]);
});

it('retires only matching settings and keeps a newer subtitle choice together', async () => {
  const s = new Session('t', 'p');
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  const camera = { id: 'look:camera', label: 'Camera', profile: { 'camoverlay.enabled': true, 'camoverlay.style': 'circle' } };
  const subtitles = (burn: boolean) => subtitleChange({ 'captions.mode': 'running', 'captions.burn': burn });
  s.edit(fb => ({ fb, changes: [camera, subtitles(true)] }));
  await s.saveFeedback();
  s.sent = s.changes;
  s.edit(fb => ({ fb, changes: [camera, subtitles(false)] }));
  s.edit((fb, changes) => ({ fb: addNote(fb, 1, 'Keep this'), changes }));
  await s.written(result([setting('camoverlay.enabled', true), setting('captions.mode', 'running')]));
  const skipped = { 'camoverlay.style': 'circle' };
  expect(s.feedbackFile().profile).toEqual({ ...skipped, ...subtitles(false).profile });
  expect(save.mock.calls.at(-1)![2]).toMatchObject({ profile: skipped, notes: [] });
  expect(s.fb.dirty).toBe(true);
  s.undo();
  expect(s.changes.at(-1)).toEqual(subtitles(false));
  s.undo();
  expect(s.feedbackFile().profile).toEqual(skipped);
  expect(s.fb.dirty).toBe(false);
  s.undo();
  expect(s.changes).toEqual([]);
});

it.each([false, true])('a refresh can split a camera choice into keys while Apply waits (new note %s)', async added => {
  const s = new Session('t', 'p');
  const read = vi.spyOn(app.client, 'feedback').mockResolvedValue({});
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  await s.loadFeedback();
  const camera = { id: 'look:camera', label: 'Camera', profile: { 'camoverlay.style': 'circle' } };
  s.edit(fb => ({ fb, changes: [camera] }));
  await s.saveFeedback();
  const sent = s.changes;
  const notes = added ? [{ t: 1, text: 'Keep this' }] : [];
  read.mockResolvedValue({ ...s.feedbackFile(), notes });
  await s.loadFeedback();
  const music = { id: 'profile:audio.music_start_s', label: 'Start music', profile: { 'audio.music_start_s': 2 } };
  s.edit((fb, changes) => ({ fb, changes: [...changes, music] }));
  await s.written(result([setting('camoverlay.style', 'circle')]), sent);
  expect(s.changes).toEqual([music]);
  expect(save.mock.calls.at(-1)![2].profile).toBeUndefined();
  expect(save.mock.calls.at(-1)![2].notes).toEqual(notes);
  s.undo();
  expect(s.changes).toEqual([]);
  expect(s.fb.dirty).toBe(false);
});

it('a reply about a vote cannot take a later change on the same item', async () => {
  const s = new Session('t', 'p');
  const item = { id: 'caption:abcdef12', rev: 'first' };
  vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  s.edit((fb, changes) => ({ fb: vote(fb, item, 'reject'), changes }));
  await s.saveFeedback();
  s.sent = s.changes;
  const correction = { ...item, label: 'Fix caption', fb: { text: 'Hello' } };
  s.edit(fb => ({ fb, changes: [correction] }));
  await s.written({ ...result([]), already: [{ id: item.id, action: 'reject' }] });
  expect(s.changes).toEqual([correction]);
  s.undo();
  expect(s.fb.votes[item.id].action).toBe('reject');
});

it('matches each queued reply to its own correction even when another Apply is already waiting', async () => {
  const s = new Session('t', 'p');
  const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
  const planned = vi.spyOn(app.client, 'planned').mockResolvedValue({ state: 'none', waiting: [] });
  vi.spyOn(app, 'toast').mockImplementation(() => {});
  await s.live.refresh();
  const id = 'caption:abcdef12';
  const correction = (text: string) => ({ id, label: 'Fix caption', fb: { text } });
  for (const text of ['one', 'two']) {
    s.edit(fb => ({ fb, changes: [correction(text)] }));
    await s.saveFeedback();
    s.sent = s.changes;
    await s.written({ ...result([]), waiting: { id: text } });
  }
  const first: Waiting = { id: 'one', kind: 'review', say: '', state: 'applied', why: null,
    result: { ...result([]), applied: [{ id, action: 'change' }] } };
  planned.mockResolvedValue({ state: 'none', waiting: [first] });
  await s.live.refresh();
  expect(s.changes).toEqual([correction('two')]);
  expect(save).toHaveBeenCalledTimes(2);
  s.undo();
  expect(s.changes).toEqual([]);
  s.redo();
  planned.mockResolvedValue({ state: 'none', waiting: [first, { ...first, id: 'two', state: 'refused', why: 'Changed' }] });
  await s.live.refresh();
  expect(s.changes).toEqual([correction('two')]);
  expect(s.canUndo).toBe(true);
});

it('a failed cleanup leaves the saved proposal removed locally and the draft ready to retry', async () => {
  const s = new Session('t', 'p');
  vi.spyOn(app, 'error').mockImplementation(() => {});
  vi.spyOn(app.client, 'feedback').mockResolvedValue({ profile: { [position]: 0.7 }, rev: 'saved' });
  const save = vi.spyOn(app.client, 'saveFeedback').mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ rev: 'retry' });
  await s.loadFeedback();
  s.sent = s.changes;
  expect(await s.dropApplied([], [setting(position, 0.7)])).toBe(false);
  expect(s.changes).toEqual([]);
  expect(s.fb.dirty).toBe(true);
  const again = new Session('t', 'p');
  await again.loadFeedback();
  expect(again.changes).toEqual([]);
  expect(await again.saveFeedback()).toBe(true);
  expect(save).toHaveBeenLastCalledWith('t', 'p', again.feedbackFile(), 'saved');
  expect(again.fb.dirty).toBe(false);
});

it.each([true, false])('a late Save reply cannot move the saved revision back (success %s)', async success => {
  const s = new Session('t', 'p');
  const error = vi.spyOn(app, 'error').mockImplementation(() => {});
  let finish!: () => void;
  const save = vi.spyOn(app.client, 'saveFeedback')
    .mockImplementationOnce(() => new Promise((resolve, reject) => {
      finish = () => success ? resolve({ rev: 'first' }) : reject(new Error('offline'));
    }))
    .mockResolvedValue({ rev: 'second' });
  s.edit(fb => ({ fb, changes: [band(0.7)] }));
  const slow = s.saveFeedback();
  s.edit(fb => ({ fb, changes: [band(0.8)] }));
  expect(await s.saveFeedback()).toBe(true);
  finish();
  await slow;
  expect(error).not.toHaveBeenCalled();
  expect(s.fb.dirty).toBe(false);
  s.undo();
  expect(s.changes).toEqual([band(0.7)]);
  expect(s.fb.dirty).toBe(true);
  await s.saveFeedback();
  expect(save).toHaveBeenLastCalledWith('t', 'p', s.feedbackFile(), 'second');
});
