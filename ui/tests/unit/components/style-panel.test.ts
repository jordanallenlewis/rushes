import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../../src/lib/api';
import StylePanel from '../../../src/components/StylePanel.svelte';
import type { NotesBody, StyleMatch, StyleNotes, Take } from '../../../src/lib/types';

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

  it('names a damaged look file while still showing the style score', async () => {
    const c = client({ styleMatch: vi.fn(async () => ({ ...match, has_look: false, look_problem: 'mine.look.json is damaged or belongs to another profile' })) });
    render(StylePanel, { profile: 'mine', own: true, client: c });
    expect(await screen.findByTestId('style-score')).toHaveTextContent('72 / 100');
    expect(screen.getByText(/mine\.look\.json is damaged/)).toHaveTextContent('Use the look of a video');
    expect(screen.queryByRole('button', { name: 'Compare the look' })).not.toBeInTheDocument();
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
    expect(await screen.findByText(/Seen in 3 of 4 takes: a, b, c/)).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: 'Not this' }));
    await waitFor(() => expect(c.profileLearnAnswer).toHaveBeenCalledWith('mine', { reject: ['captions.position'] }));
    await fireEvent.click(screen.getByRole('button', { name: 'Accept' }));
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
});
