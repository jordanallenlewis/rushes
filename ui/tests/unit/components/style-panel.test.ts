import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../../src/lib/api';
import StylePanel from '../../../src/components/StylePanel.svelte';
import type { NotesBody, RulesBody, StyleMatch, StyleNotes, StyleRule, StyleRules, Take } from '../../../src/lib/types';

const match: StyleMatch = {
  score: 72, profile: 'mine', measured: {}, unmeasured: [],
  targets: [
    { metric: 'cuts_per_min', what: 'cuts a minute', value: 12, tolerance: 3, weight: 1, measured: 20, error: 8, score: 0, direction: 'lower', keys: ['cut.max_pause'] },
    { metric: 'caption_chars_per_line', what: 'caption characters a line', value: 20, tolerance: 5, weight: 1, measured: 21, error: 1, score: 100, direction: null, keys: [] },
  ],
};
const notes: StyleNotes = {
  phrases: ['tight cuts', 'no music'], unmapped: [], unchanged: [], conflicts: [], blocked_by_lock: [], warnings: [],
  rows: [
    { phrase: 'tight cuts', key: 'cut.max_pause', current: 0.6, proposed: 0.35, why: '', source: 'phrasebook', sure: true, label: 'Longest pause kept (s)' },
    { phrase: 'no music', key: 'sound.music', current: 'auto', proposed: 'none', why: '', source: 'phrasebook', sure: true, label: 'Music' },
  ],
};

function client(over: Record<string, unknown> = {}) {
  return {
    takes: vi.fn(async (): Promise<Take[]> => [{ take: 'take1', path: '', videos: [], profiles: ['mine'], runs: [] }]),
    styleMatch: vi.fn(async () => match),
    profileExplain: vi.fn(async () => [
      { key: 'captions.size', value: 0.05, from: 'mine.toml [locked]' },
      { key: 'cut.max_pause', value: 0.6, from: 'built-in talking-head' },
    ]),
    profileHistory: vi.fn(async () => ({ profile: 'mine', versions: [] })),
    profileLearn: vi.fn(async () => ({ rows: [], blocked_by_lock: [], rejected: [], takes: [] })),
    profileLearnAnswer: vi.fn(async () => ({ rows: [], blocked_by_lock: [], rejected: [], takes: [], written: [] })),
    profileNotes: vi.fn(async (_p: string, b: NotesBody) => (b.write ? { ...notes, saved: Object.fromEntries(b.rows!.map((r) => [r.key, r.value])) } : notes)),
    ...over,
  };
}

describe('StylePanel', () => {
  afterEach(cleanup);

  it('scores the newest take, says which way each target is off, and opens its keys on click', async () => {
    const c = client();
    render(StylePanel, { profile: 'mine', own: true, client: c });
    expect(await screen.findByTestId('style-score')).toHaveTextContent('72 / 100');
    expect(c.styleMatch).toHaveBeenCalledWith('take1', 'mine');
    const off = screen.getByText('cuts a minute').closest('button')!;
    expect(off).toHaveTextContent('Too high');
    expect(screen.getByText('caption characters a line').closest('button')).toHaveTextContent('On target');
    await fireEvent.click(off);
    expect(screen.getByText(/Settings that move it/)).toHaveTextContent('cut.max_pause');
  });

  it('gives no score for a look nobody could read, and says why', async () => {
    const parts = [{ part: 'ink', title: 'Colour of the words', score: null, on_purpose: false }];
    const kept = [{ part: 'camera', what: 'Camera moves', why: 'It could not be read well and nobody answered.', unknown: true }, { part: null, what: 'Black bars', why: 'The picture fills the frame.' }];
    const c = client({ styleMatch: vi.fn(async () => ({ ...match, has_look: true, look: { score: null, why: 'Too little of the look could be read.', parts, kept } })) });
    render(StylePanel, { profile: 'mine', own: true, client: c });
    await fireEvent.click(await screen.findByRole('button', { name: 'Compare the look' }));
    expect(await screen.findByTestId('look-score')).toHaveTextContent('No score');
    expect(screen.getByText('Too little of the look could be read.')).toBeInTheDocument();
    expect(screen.getByText('Camera moves').closest('li')).toHaveTextContent('Could not be told');
    expect(screen.getByText('Black bars').closest('li')).toHaveTextContent('Not counted');
  });

  it('maps notes to a diff and writes only the checked rows into your own profile', async () => {
    const c = client();
    render(StylePanel, { profile: 'mine', own: true, client: c });
    await fireEvent.input(screen.getByRole('textbox', { name: 'Describe your style' }), { target: { value: 'tight cuts, no music' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Show the settings' }));
    const boxes = await screen.findAllByRole('checkbox');
    expect(boxes).toHaveLength(2);
    await fireEvent.click(boxes[0]); // leave cut.max_pause alone
    await fireEvent.click(screen.getByRole('button', { name: 'Write the checked settings' }));
    await waitFor(() => expect(c.profileNotes).toHaveBeenLastCalledWith('mine', { text: 'tight cuts, no music', write: true, rows: [{ key: 'sound.music', value: 'none', phrase: 'no music' }] }));
    expect(await screen.findByText(/Saved in mine\. Music: none/)).toBeInTheDocument();
  });

  const type = async (text: string) => {
    await fireEvent.input(screen.getByRole('textbox', { name: 'Describe your style' }), { target: { value: text } });
    await fireEvent.click(screen.getByRole('button', { name: 'Show the settings' }));
  };

  it('saves the values on the screen for the words they came from, also when the field changed since', async () => {
    const onwrote = vi.fn();
    const zooms = { ...notes, rows: [{ phrase: 'a few zooms', key: 'moves.max_per_min', current: 0, proposed: 3, why: '', source: 'model' as const, sure: false, label: 'Most camera moves a minute' }] };
    const c = client({ profileNotes: vi.fn(async (_p: string, b: NotesBody) => (b.write ? { ...zooms, saved: { 'moves.max_per_min': 3 } } : zooms)) });
    render(StylePanel, { profile: 'mine', own: true, client: c, onwrote });
    await type('a few zooms');
    const box = await screen.findByRole('checkbox', { name: /Most camera moves a minute/ });
    expect(box).not.toBeChecked(); // the AI's idea: the person ticks it
    expect(screen.getByRole('button', { name: 'Write the checked settings' })).toBeDisabled();
    await fireEvent.click(box);
    await fireEvent.input(screen.getByRole('textbox', { name: 'Describe your style' }), { target: { value: 'something else' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Write the checked settings' }));
    await waitFor(() => expect(c.profileNotes).toHaveBeenLastCalledWith('mine', { text: 'a few zooms', write: true, rows: [{ key: 'moves.max_per_min', value: 3, phrase: 'a few zooms' }] }));
    await waitFor(() => expect(onwrote).toHaveBeenCalledWith({ 'moves.max_per_min': 3 }));
  });

  it('lists every wish that sets nothing, with why', async () => {
    const c = client({ profileNotes: vi.fn(async () => ({ ...notes, unmapped: ['keep my jokes'], unchanged: [{ ...notes.rows[0], phrase: 'relaxed pace' }], conflicts: [{ ...notes.rows[0], phrase: 'slow cuts', kept: 'tight cuts' }], ai: { state: 'used', message: '' } })) });
    render(StylePanel, { profile: 'mine', own: true, client: c });
    await type('keep my jokes');
    expect(await screen.findByRole('list', { name: 'Not set, no sure match. Look in All settings' })).toHaveTextContent('keep my jokes');
    const same = screen.getByRole('list', { name: 'Left as it is' });
    expect(same).toHaveTextContent('relaxed pace');
    expect(same).toHaveTextContent('“tight cuts” already sets Longest pause kept (s)');
  });

  it('says how a transition looks in the notes, never its code', async () => {
    const row = { ...notes.rows[0], key: 'transitions.cut', label: 'At cuts', phrase: 'hard cuts', current: { style: 'none' }, proposed: { style: 'none' }, says: undefined };
    const c = client({
      profileNotes: vi.fn(async (_p: string, b: NotesBody) => (b.write ? { ...notes, rows: [], saved: { 'transitions.broll_in': { style: 'whip', duration_s: 0.2 } } }
        : { ...notes, rows: [{ ...row, key: 'transitions.broll_in', label: 'Into extra clips', current: {}, proposed: { style: 'whip', duration_s: 0.2 } }], unchanged: [row, { ...row, phrase: 'straight cuts', says: 'At cuts: a straight cut' }], ai: { state: 'unused' as const, message: '' } })),
    });
    render(StylePanel, { profile: 'mine', own: true, client: c });
    await type('hard cuts, a whip into b-roll');
    expect(await screen.findByRole('list', { name: 'Left as it is' })).toHaveTextContent('At cuts is already straight cut');
    expect(screen.getByRole('list', { name: 'Left as it is' })).toHaveTextContent('Already so. At cuts: a straight cut');
    expect(screen.getByTestId('style-panel').textContent).not.toMatch(/[{}]|duration_s/);
    await fireEvent.click(screen.getByRole('button', { name: 'Write the checked settings' }));
    await waitFor(() => expect(screen.getByTestId('notes-status')).toHaveTextContent('Into extra clips: whip, 0.2 s'));
  });

  it('shows that it works and for how long, and Cancel ends the wait at once', async () => {
    let signal: AbortSignal | undefined;
    const c = client({ profileNotes: vi.fn((_p: string, _b: NotesBody, s?: AbortSignal) => new Promise<never>((_ok, no) => { signal = s; s?.addEventListener('abort', () => no(new ApiError(0, null))); })) });
    render(StylePanel, { profile: 'mine', own: true, client: c });
    await type('no music');
    expect(await screen.findByTestId('notes-wait')).toHaveTextContent('Matching your words to settings');
    await waitFor(() => expect(screen.getByTestId('notes-wait')).toHaveTextContent('1 s'), { timeout: 2500 });
    await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(signal?.aborted).toBe(true);
    expect(screen.queryByTestId('notes-wait')).toBeNull();
    expect(screen.getByTestId('notes-status')).toHaveTextContent('Cancelled. Nothing was changed.');
    expect(screen.getByRole('button', { name: 'Show the settings' })).toHaveFocus();
  });

  it('says a failure in a plain sentence with the next step', async () => {
    render(StylePanel, { profile: 'mine', own: true, client: client({ profileNotes: vi.fn(async () => { throw new ApiError(0, null); }) }) });
    await type('no music');
    expect(await screen.findByText(/Rushes is not reachable\. Check that it is still running, then try again\./)).toBeInTheDocument();
  });

  it('names each setting in words, with its key beside it', async () => {
    render(StylePanel, { profile: 'mine', own: true, client: client({ profileExplain: vi.fn(async () => [{ key: 'captions.halo_above', label: 'Captions: halo above', about: 'How bright the picture is before captions get a halo', value: 150, from: 'base' }]) }) });
    expect((await screen.findByText('Captions: halo above')).closest('dt')).toHaveTextContent('How bright the picture is before captions get a halo');
  });

  it('never offers to write a built-in profile', async () => {
    render(StylePanel, { profile: 'talking-head', own: false, client: client() });
    await fireEvent.input(screen.getByRole('textbox', { name: 'Describe your style' }), { target: { value: 'no music' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Show the settings' }));
    expect(await screen.findByText(/Duplicate it to write these/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Write the checked settings' })).toBeNull();
  });

  it('shows locks on the look and keeps every setting behind All settings', async () => {
    render(StylePanel, { profile: 'mine', own: true, client: client() });
    const size = await screen.findByText('Size (share of the frame)');
    expect(size.closest('div')).toHaveTextContent('Locked');
    expect(screen.getByText(/All settings \(2\)/).closest('details')).not.toHaveAttribute('open');
  });

  it('offers learned suggestions with their evidence and answers them', async () => {
    const row = { key: 'captions.position', current: 0.915, proposed: 0.82, why: 'You moved the captions.', rule: 'profile', confidence: 0.75, evidence: { takes: ['a', 'b', 'c'], decisions: [], of: 4 } };
    const c = client({ profileLearn: vi.fn(async () => ({ rows: [row], blocked_by_lock: [], rejected: [], takes: ['a', 'b', 'c', 'd'] })) });
    render(StylePanel, { profile: 'mine', own: true, client: c });
    expect(await screen.findByText('You did this in 3 of 4 videos: a, b, c')).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: 'Not in my style' }));
    await waitFor(() => expect(c.profileLearnAnswer).toHaveBeenCalledWith('mine', { reject: ['captions.position'] }));
    await fireEvent.click(screen.getByRole('button', { name: 'Every video' }));
    await waitFor(() => expect(c.profileLearnAnswer).toHaveBeenCalledWith('mine', { accept: ['captions.position'] }));
  });

  it('shows how much it asks and what is no longer asked, and asks again', async () => {
    const learned = { rows: [], blocked_by_lock: [], rejected: [], takes: [], settled: [{ what: 'sound', about: 'Sound', values: { 'sound.music': 'none' } }] };
    const c = client({
      profileLearn: vi.fn(async () => learned),
      profileExplain: vi.fn(async () => [{ key: 'review.level', value: '', from: 'defaults' }]),
      profileNotes: vi.fn(async () => ({ ...notes, saved: { 'review.level': 'hands-off' } })),
    });
    render(StylePanel, { profile: 'mine', own: true, client: c });
    const level = await screen.findByLabelText('How much it asks at first');
    await fireEvent.change(level, { target: { value: 'hands-off' } });
    await waitFor(() => expect(c.profileNotes).toHaveBeenCalledWith('mine', { write: true, rows: [{ key: 'review.level', value: 'hands-off', phrase: 'chosen in the studio' }] }));
    expect(await screen.findByText(/What you choose in a project wins/)).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: 'Ask me again: Sound' }));
    await waitFor(() => expect(c.profileLearnAnswer).toHaveBeenCalledWith('mine', { ask_again: ['sound'] }));
  });

  // ---- the rules of the style (capability style_rules)
  const px = { kind: 'number' as const, min: 0.01, max: 0.2, whole: false, unit: 'px', scale: 1080, offset: 0, step: 1 };
  const size: StyleRule = { key: 'captions.size', label: 'Caption size', says: 'Captions 80 px high', value: 0.074074, on: true, else: 'Captions 84 px high', from: 'from your style notes: “big captions”', at: '2026-12-03', state: 'ai', edit: px, undo: 'Captions 54 px high' };
  const joinEdit = { kind: 'join' as const, max: 1, choices: [{ value: '', label: 'What suits the picture' }, { value: 'none', label: 'Straight cut' }, { value: 'dissolve', label: 'Dissolve' }] };
  const doc: StyleRules = {
    profile: 'mine', own: true, notes: 'big captions', rules: [size],
    settings: [{ ...size }, { key: 'cut.max_pause', label: 'Longest pause kept', says: 'Pauses of at most 0.6 s', value: 0.6, state: 'locked', edit: { ...px, unit: 's', scale: 1, step: 0.05, min: 0.1, max: null } },
      { key: 'transitions.cut', label: 'At cuts', says: 'At cuts: what suits the picture', value: {}, state: 'ai', edit: joinEdit }],
  };
  const explained = [{ key: 'captions.size', value: 0.074074, from: 'mine.toml' }, { key: 'cut.max_pause', value: 0.6, from: 'x' }, { key: 'transitions.cut', value: {}, from: 'x' }];
  function ruled(over: Record<string, unknown> = {}) {
    return client({
      profileExplain: vi.fn(async () => explained), profileRules: vi.fn(async () => doc), changeRules: vi.fn(async (_p: string, _b: RulesBody) => doc),
      restoreProfile: vi.fn(async () => ({})), profileExport: vi.fn(async () => ({ file: 'mine.rushes-profile.toml', text: 'x', lock_file: 'mine.lock.json', lock: '{}', left_out: [{ key: 'style.notes', label: 'Style: notes', why: 'yours' }] })),
      profileHistory: vi.fn(async () => ({ profile: 'mine', versions: [{ n: 1, file: 'x', at: '20261203T101500Z', reason: 'rules: set captions.size' }] })), ...over,
    });
  }
  const last = (c: ReturnType<typeof ruled>) => (c as unknown as { changeRules: ReturnType<typeof vi.fn> }).changeRules.mock.lastCall?.slice(0, 2);

  it('lists every rule as a sentence with where it came from, and changes nothing by itself', async () => {
    const c = ruled();
    render(StylePanel, { profile: 'mine', own: true, client: c, rules: true });
    const rule = (await screen.findByText('Captions 80 px high')).closest('li')!;
    expect(rule).toHaveTextContent('From your style notes: “big captions” · 3 December 2026');
    expect(last(c)).toBeUndefined();
    await fireEvent.click(within(rule).getByRole('switch'));
    expect(last(c)).toEqual(['mine', { off: ['captions.size'] }]);
    await waitFor(() => expect(within(rule).getByRole('button', { name: /^Undo/ })).toBeEnabled());
    await fireEvent.click(within(rule).getByRole('button', { name: /^Undo/ }));
    expect(last(c)).toEqual(['mine', { undo: ['captions.size'] }]);
  });

  it('changes a rule in pixels, and offers one click back', async () => {
    const c = ruled();
    render(StylePanel, { profile: 'mine', own: true, client: c, rules: true });
    await fireEvent.click(await screen.findByRole('button', { name: 'Change: Captions 80 px high' }));
    const rule = screen.getByText('Captions 80 px high').closest('li')!;
    const field = within(rule).getByRole('spinbutton', { name: 'Caption size, px' });
    expect(field).toHaveValue(80);
    await fireEvent.change(field, { target: { value: '64' } });
    expect(last(c)).toEqual(['mine', { set: { 'captions.size': 0.059259 } }]);
    await fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    expect(last(c)).toEqual(['mine', { undo: ['captions.size'] }]);
  });

  it('sets a transition and a lock in the look, in one place', async () => {
    const c = ruled();
    render(StylePanel, { profile: 'mine', own: true, client: c, rules: true });
    const cuts = await screen.findByRole('combobox', { name: 'At cuts' });
    expect(screen.getByRole('heading', { name: 'Transitions' })).toBeInTheDocument();
    await fireEvent.change(cuts, { target: { value: 'none' } });
    expect(last(c)).toEqual(['mine', { set: { 'transitions.cut': { style: 'none' } } }]);
    await waitFor(() => expect(cuts).toBeEnabled());
    const lock = screen.getByRole('button', { name: 'Lock Longest pause kept (s)' });
    expect(lock).toHaveAttribute('aria-pressed', 'true');
    await fireEvent.click(lock);
    expect(last(c)).toEqual(['mine', { unlock: ['cut.max_pause'] }]);
  });

  it.each(['cut.fillers', 'broll.enabled', 'broll.max_per_min'])('confirms unlocking %s without promising who can change it', async (key) => {
    const setting = { ...size, key, state: 'locked' };
    const c = ruled({
      profileExplain: async () => [{ key, value: 1, from: 'mine' }],
      profileRules: async () => ({ ...doc, settings: [setting] }),
      changeRules: async () => { setting.state = 'fixed'; return { ...doc, settings: [setting] }; },
    });
    render(StylePanel, { profile: 'mine', own: true, client: c, rules: true });
    await fireEvent.click(await screen.findByRole('button', { name: /^Lock / }));
    expect(await screen.findByText(/^You unlocked “.+”\.$/)).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: /^Lock / })).toHaveTextContent('Fixed');
  });

  it('keeps history and export in a menu, and goes back to a version', async () => {
    const c = ruled();
    URL.createObjectURL = vi.fn(() => 'blob:x'); URL.revokeObjectURL = vi.fn();
    render(StylePanel, { profile: 'mine', own: true, client: c, rules: true });
    const menu = within(await screen.findByTestId('style-menu'));
    expect(screen.getByTestId('style-menu')).not.toHaveAttribute('open');
    expect(menu.getByText(/3 December 2026, 10:15/)).toHaveTextContent(/Before: (Caption size|captions\.size) changed/);
    await fireEvent.click(menu.getByRole('button', { name: 'Go back to version 1', hidden: true }));
    expect((c as unknown as { restoreProfile: unknown }).restoreProfile).toHaveBeenCalledWith('mine', 1);
    await fireEvent.click(menu.getByRole('button', { name: 'Export mine', hidden: true }));
    expect(await menu.findByText(/Saved mine\.rushes-profile\.toml and mine\.lock\.json\. Not in the file: Style: notes\./)).toBeInTheDocument();
  });

  it('tells the page what the file says after a change, so the sliders follow', async () => {
    const onsync = vi.fn();
    render(StylePanel, { profile: 'mine', own: true, client: ruled(), rules: true, onsync });
    const rule = (await screen.findByText('Captions 80 px high')).closest('li')!;
    expect(onsync).not.toHaveBeenCalled();
    await fireEvent.click(within(rule).getByRole('switch'));
    await waitFor(() => expect(onsync).toHaveBeenCalledWith({ 'captions.size': 0.074074 }, expect.objectContaining({ 'cut.max_pause': 0.6 })));
  });

  it('shows a built-in style without any control that would write', async () => {
    render(StylePanel, { profile: 'talking-head', own: false, client: ruled(), rules: true });
    expect((await screen.findByText('At cuts')).closest('div')).toHaveTextContent('what suits the picture');
    expect(screen.queryByTestId('style-rules')).toBeNull();
    expect(screen.queryByRole('button', { name: /^Lock/ })).toBeNull();
  });

  it('opens a target on the settings that move it, to change them there', async () => {
    const c = ruled();
    render(StylePanel, { profile: 'mine', own: true, client: c, rules: true });
    await fireEvent.click((await screen.findByText('cuts a minute')).closest('button')!);
    const mover = within(await waitFor(() => { const m = document.querySelector('.movers'); expect(m).not.toBeNull(); return m as HTMLElement; }));
    await fireEvent.change(mover.getByRole('spinbutton', { name: 'Longest pause kept, s' }), { target: { value: '0.4' } });
    expect(last(c)).toEqual(['mine', { set: { 'cut.max_pause': 0.4 } }]);
  });

  it('finds any setting behind All settings', async () => {
    render(StylePanel, { profile: 'mine', own: true, client: ruled(), rules: true });
    const all = (await screen.findByText('All settings (3)')).closest('details')!;
    await fireEvent.input(within(all).getByRole('searchbox', { hidden: true, name: 'Search the settings' }), { target: { value: 'max_pause' } });
    expect([...all.querySelectorAll('[data-key]')].map((x) => x.getAttribute('data-key'))).toEqual(['cut.max_pause']);
  });
});
