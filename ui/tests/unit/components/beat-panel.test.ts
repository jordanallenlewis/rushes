import { cleanup, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it } from 'vitest';
import BeatPanel from '../../../src/components/BeatPanel.svelte';
import { BoardSession } from '../../../src/lib/boardSession.svelte';
import type { BoardAnswer } from '../../../src/lib/storyboard';

afterEach(cleanup);
const jane = { maker: 'Jane Doe', terms: 'CC BY 4.0', url: 'https://example.org/by', page: 'https://example.org/ice', credit: true };

function open(source?: object) {
  const b = new BoardSession({} as never, 'take', 'profile');
  const beat = { id: 'b1', keep: true, at: { file: 'a.mov', t0: 0, t1: 4 }, rank: 1, why: '', heard: { text: 'The ice', trims: [] }, title: 'The ice', next: null, seen: { kind: 'clip', file: 'ice.mkv', from: 0, hold: 2, shows: 'Ice' } };
  const file = { key: 'k', kind: 'video', duration: 9, voice: false, light: [], ...(source ? { found: true, source } : {}) };
  b.answer = { state: 'ready', rev: 'r', newest: 'r', board: { title: '', beats: [beat], left_out: [], questions: [], problems: [] }, words: { b1: { words: [], before: null, after: null } }, files: { 'ice.mkv': file }, captions: {}, log: { start: {}, operations: [] } } as unknown as BoardAnswer;
  const no = () => {};
  render(BeatPanel, { b, id: 'b1', onremove: no, onback: no, onmove: no, onstep: no, onfind: no });
}

it('says whose the picture of a part is, and its terms', () => {
  open(jane);
  expect(screen.getByText(/By Jane Doe/)).toHaveTextContent('By Jane Doe, CC BY 4.0, its page. The description credits it.');
  expect(screen.getByRole('link', { name: 'CC BY 4.0' })).toHaveAttribute('href', jane.url);
  expect(screen.getByRole('link', { name: 'its page' })).toHaveAttribute('href', jane.page);
});
it('says nothing of a clip of your own', () => {
  open();
  expect(screen.queryByText(/its page/)).toBeNull();
});
