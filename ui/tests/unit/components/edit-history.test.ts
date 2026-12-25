import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import EditHistory from '../../../src/components/EditHistory.svelte';
import { app } from '../../../src/lib/app.svelte';
import { Session } from '../../../src/lib/session.svelte';
import type { EditChange, EditStepDone, EditsView } from '../../../src/lib/types';

const at = '2026-12-21T10:00:00Z';
const change = (op: string, say: string, more: Partial<EditChange> = {}): EditChange => ({ op, say, by: 'person', at, state: 'on', why: [], sections: ['cut'], ...more });
const view = (more: Partial<EditsView> = {}): EditsView => ({
  changes: [change('a', 'Cut the second sentence'), change('b', 'Other caption', { by: 'model' })], versions: [], undo: 'b', redo: null, total: 2, written: true, waiting: null, ...more,
});
const done = (edits: EditsView, more: Partial<EditStepDone> = {}): EditStepDone => ({ changed: true, say: 'Done.', ops: ['x'], ask: [], written: true, effect: null, edits, ...more });
const waiting = { stages: ['captions', 'render'], pieces: [], seconds: 40, kept: false, say: 'Makes 2 steps again. Time: about 40 seconds.' };

let s: Session;
beforeEach(() => {
  app.caps = { ...app.caps, edits: true };
  s = new Session('t', 'p');
  s.edits.view = view();
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('EditHistory', () => {
  it('lists the changes newest first, with who made each', () => {
    render(EditHistory, { s });
    const rows = within(screen.getByRole('region', { name: 'Changes' })).getAllByRole('listitem');
    expect(rows.map((r) => r.querySelector('.say')?.textContent)).toEqual(['Other caption', 'Cut the second sentence']);
    expect(rows[0].querySelector('small')).toHaveTextContent(/^Agent, /);
    expect(rows[1].querySelector('small')).toHaveTextContent(/^You, /);
  });

  it('undoes an older change by its id, says so, and offers to put it back', async () => {
    const step = vi.spyOn(app.client, 'editStep').mockResolvedValue(done(view({ changes: [change('a', 'Cut the second sentence', { state: 'undone' }), change('b', 'Other caption')], redo: 'x' }), { say: 'Undone: Cut the second sentence.' }));
    render(EditHistory, { s });
    await fireEvent.click(screen.getByRole('button', { name: 'Undo: Cut the second sentence' }));
    expect(step).toHaveBeenCalledWith('t', 'p', { action: 'undo', op: 'a' });
    expect(await screen.findByRole('status')).toHaveTextContent('Undone: Cut the second sentence.');
    await fireEvent.click(screen.getByRole('button', { name: 'Put back: Cut the second sentence' }));
    expect(step).toHaveBeenLastCalledWith('t', 'p', { action: 'redo', op: 'a' });
  });

  it('keeps the question when a later change has to go with it, and yes sends both', async () => {
    const step = vi.spyOn(app.client, 'editStep').mockResolvedValueOnce(done(view(), { changed: false, ask: [{ op: 'b', say: 'Other caption', why: 'It needs it.' }] })).mockResolvedValue(done(view()));
    expect(await s.edits.undo('a')).toBe(false);
    expect(s.edits.asking?.ask.map((x) => x.op)).toEqual(['b']);
    await s.undoTogether();
    expect(step).toHaveBeenLastCalledWith('t', 'p', { action: 'undo', op: 'a', agreed: ['b'] });
    expect(s.edits.asking).toBeNull();
  });

  it('undoes only this one when that is the answer', async () => {
    const step = vi.spyOn(app.client, 'editStep').mockResolvedValueOnce(done(view(), { changed: false, ask: [{ op: 'b', say: 'Other caption', why: 'It changed a caption again.' }] })).mockResolvedValue(done(view({ undo: 'b', redo: 'x' })));
    await s.edits.undo('a');
    await s.undoOnlyThis();
    expect(step).toHaveBeenLastCalledWith('t', 'p', { action: 'undo', op: 'a', alone: true });
    expect(s.edits.asking).toBeNull();
    await s.redoAny();
    expect(step).toHaveBeenLastCalledWith('t', 'p', { action: 'redo', op: 'x' });
  });

  it('says what the next run makes, and updates the video only when asked', async () => {
    s.edits.view = view({ waiting });
    const onupdate = vi.fn();
    render(EditHistory, { s, onupdate });
    expect(screen.getByText('Makes 2 steps again. Time: about 40 seconds.')).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: 'Update the video' }));
    expect(onupdate).toHaveBeenCalledOnce();
  });

  it('while a run is working, the changes wait and there is nothing to start', () => {
    s.edits.view = view({ waiting, written: false });
    render(EditHistory, { s, onupdate: vi.fn() });
    expect(screen.getByText(/A run is working/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Update the video' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Undo: Other caption' })).toBeEnabled();
  });

  it('names a version, compares it with now, goes back and takes the name away', async () => {
    const step = vi.spyOn(app.client, 'editStep').mockResolvedValue(done(view({ versions: [{ op: 'n', name: 'First', at, by: 'person', after: 1 }], total: 3 })));
    const compare = vi.spyOn(app.client, 'compareEdits').mockResolvedValue({ differences: [{ entry: 'captions/4', say: 'A caption: only in the second', was: null, now: {} }] });
    render(EditHistory, { s });
    await fireEvent.click(screen.getByRole('button', { name: 'Name this version' }));
    await fireEvent.input(screen.getByLabelText('Name of this version'), { target: { value: 'First' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(step).toHaveBeenCalledWith('t', 'p', { action: 'name', name: 'First' });
    await fireEvent.click(await screen.findByRole('button', { name: 'Compare “First” with now' }));
    expect(compare).toHaveBeenCalledWith('t', 'n', undefined);
    expect(await screen.findByText('A caption: only in the edit now')).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: 'Go back to “First”' }));
    expect(step).toHaveBeenLastCalledWith('t', 'p', { action: 'back', op: 'n' });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Take the name “First” away' })).toBeEnabled());
    await fireEvent.click(screen.getByRole('button', { name: 'Take the name “First” away' }));
    expect(step).toHaveBeenLastCalledWith('t', 'p', { action: 'forget', op: 'n' });
  });

  it('shows a long history in parts', async () => {
    s.edits.view = view({ changes: Array.from({ length: 130 }, (_, i) => change(`c${i}`, `Change ${i}`)) });
    render(EditHistory, { s });
    expect(document.querySelectorAll('.say')).toHaveLength(60);
    await fireEvent.click(screen.getByRole('button', { name: 'Show older changes (70)' }));
    expect(document.querySelectorAll('.say')).toHaveLength(120);
  });

  it('a project that cannot be changed here shows the list without steps', () => {
    render(EditHistory, { s, readOnly: true });
    expect(screen.queryByRole('button', { name: /^Undo:/ })).toBeNull();
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled();
  });
});

describe('Undo and Redo over unsaved decisions and applied changes', () => {
  const note = (text: string) => s.edit((fb, changes) => ({ fb: { ...fb, notes: [...fb.notes, { t: 1, text }] as typeof fb.notes }, changes }));

  it('takes the unsaved decision first, then the applied change, and brings them back the other way round', async () => {
    const step = vi.spyOn(app.client, 'editStep').mockResolvedValue(done(view({ undo: 'a', redo: 'x' })));
    note('one');
    await s.undoAny();
    expect(s.fb.notes).toHaveLength(0);
    expect(step).not.toHaveBeenCalled();
    await s.undoAny();
    expect(step).toHaveBeenLastCalledWith('t', 'p', { action: 'undo', op: 'b' });
    await s.redoAny();
    expect(step).toHaveBeenLastCalledWith('t', 'p', { action: 'redo', op: 'x' });
    expect(s.fb.notes).toHaveLength(0);
    await s.redoAny();
    expect(s.fb.notes).toHaveLength(1);
  });

  it('a second press while the first is on its way does not undo two', async () => {
    let answer: (x: EditStepDone) => void = () => undefined;
    const step = vi.spyOn(app.client, 'editStep').mockReturnValue(new Promise((r) => (answer = r)));
    const first = s.undoAny();
    await s.undoAny();
    answer(done(view()));
    await first;
    expect(step).toHaveBeenCalledOnce();
  });
});
