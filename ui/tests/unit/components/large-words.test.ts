import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import LargeWords from '../../../src/components/LargeWords.svelte';
import { BoardSession } from '../../../src/lib/boardSession.svelte';
import { addUp, type Operation } from '../../../src/lib/editLog';
import type { BoardAnswer } from '../../../src/lib/storyboard';

const ENTRY = 'beats/b1/type@2000';
const block = { t: 2, n: 3, text: 'Every single record', words: ['Every', 'single', 'record'].map((text) => ({ text })), lines: [2, 1], big: -1, place: [0.1, 0.2] };
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function open(entries: Record<string, unknown>, blocks: unknown[]) {
  const b = new BoardSession({} as never, 'take', 'profile');
  const words = [['Every', 2, 2.3], ['single', 2.3, 2.6], ['record', 2.6, 3]];
  b.answer = { state: 'ready', log: { start: entries, operations: [] }, type: { making: false, problem: null }, words: { b1: { words, type: blocks } } } as unknown as BoardAnswer;
  const sent: object[] = [];
  vi.spyOn(b as unknown as { push(row: object): void }, 'push').mockImplementation((row) => { sent.push(row); });
  render(LargeWords, { b, id: 'b1' });
  /** What the edits sent so far leave behind, by the same sum the server does. */
  const left = () => addUp(entries, sent.map((row, n) => ({ schema: 'rushes.edit_log/1', op: `op${n}`, by: 'person', at: '2026-01-01T00:00:00Z', needs: [], ...row }) as unknown as Operation)).entries;
  return left;
}

it('brings words back large with the size they had', async () => {
  const left = open({ [ENTRY]: { type: { words: 3, size: 1.2, off: true } } }, []);
  await fireEvent.click(screen.getByText('Large again'));
  expect(left()).toEqual({ [ENTRY]: { type: { words: 3, size: 1.2 } } });
});
it('brings words back as they were proposed when nothing else was changed', async () => {
  const left = open({ [ENTRY]: { type: { words: 3, off: true } } }, []);
  await fireEvent.click(screen.getByText('Large again'));
  expect(left()).toEqual({});
});
it('goes back to the first version', async () => {
  const left = open({ [ENTRY]: { type: { words: 3, size: 1.2 } } }, [{ ...block, edit: { size: 1.2 } }]);
  await fireEvent.click(screen.getByRole('button', { expanded: false }));
  await fireEvent.click(screen.getByText('As proposed'));
  expect(left()).toEqual({});
});
