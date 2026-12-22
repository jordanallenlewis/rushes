import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import StylePanel from '../../../src/components/StylePanel.svelte';
import type { StyleMatch, StyleNotes, Take } from '../../../src/lib/types';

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
    { phrase: 'tight cuts', key: 'cut.max_pause', current: 0.6, proposed: 0.35, why: '', source: 'phrasebook' },
    { phrase: 'no music', key: 'sound.music', current: 'auto', proposed: 'none', why: '', source: 'phrasebook' },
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
    profileNotes: vi.fn(async (_p: string, b: { write?: boolean; accept?: string[] }) => (b.write ? { ...notes, written: b.accept } : notes)),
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

  it('maps notes to a diff and writes only the checked rows into your own profile', async () => {
    const c = client();
    render(StylePanel, { profile: 'mine', own: true, client: c });
    await fireEvent.input(screen.getByRole('textbox', { name: 'Describe your style' }), { target: { value: 'tight cuts, no music' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Show the settings' }));
    const boxes = await screen.findAllByRole('checkbox');
    expect(boxes).toHaveLength(2);
    await fireEvent.click(boxes[0]); // leave cut.max_pause alone
    await fireEvent.click(screen.getByRole('button', { name: 'Write the checked settings' }));
    await waitFor(() => expect(c.profileNotes).toHaveBeenLastCalledWith('mine', { text: 'tight cuts, no music', write: true, accept: ['sound.music'] }));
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
});
