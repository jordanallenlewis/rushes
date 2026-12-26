import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { flushSync } from 'svelte';
import { afterEach, expect, it, vi } from 'vitest';
import LineWords from '../../../src/components/LineWords.svelte';
import { BoardSession } from '../../../src/lib/boardSession.svelte';
import { IdeaSession } from '../../../src/lib/ideaSession.svelte';
import type { IdeaScript, ScriptLine } from '../../../src/lib/types';

const line = (more: Partial<ScriptLine> = {}): ScriptLine => ({ line: 2, n: 200, say: 'The water went down.', seconds: 2, why: '', picture: { kind: 'auto' }, shows: '', problems: [], ...more });
const script = (l: ScriptLine) => ({ state: 'ready', lines: [line({ line: 1, n: 100 }), l] }) as IdeaScript;
const odd = 'the number 42 is not in your idea. Look whether it is right, or say where it comes from (source)';
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function open(l: ScriptLine) {
  const change = vi.fn().mockResolvedValue({ changed: [], script: script(line({ say: 'It fell.' })), making: { state: 'running' } });
  const b = new BoardSession({ ideaChange: change } as never, 'boat', 'idea');
  vi.spyOn(b, 'refresh').mockResolvedValue();
  const idea = new IdeaSession(b);
  idea.script = script(l);
  const { rerender } = render(LineWords, { idea, line: l });
  return { b, idea, change, rerender };
}
const send = () => screen.getByRole('button', { name: 'Say this instead' });

it('finds the line a part was spoken from', () => {
  const { idea } = open(line());
  expect(idea.lineOf('line-0200.mov')?.line).toBe(2);
  expect(idea.lineOf('holiday.mov')).toBeNull();
});

it('sends other words by the place of the line, and shows that it is being made', async () => {
  const { b, idea, change } = open(line());
  const box = screen.getByLabelText('Says');
  expect(send()).toBeDisabled();
  await fireEvent.input(box, { target: { value: ' The water  went down. ' } });
  expect(send()).toBeDisabled(); // the same words
  await fireEvent.input(box, { target: { value: '' } });
  expect(send()).toBeDisabled();
  await fireEvent.input(box, { target: { value: 'It fell.' } });
  await fireEvent.click(send());
  expect(change).toHaveBeenCalledExactlyOnceWith('boat', 'idea', [{ do: 'say', line: 2, text: 'It fell.' }], true);
  await waitFor(() => expect(b.busy).toBe(true));
  expect(idea.lineOf('line-0200.mov')?.say).toBe('It fell.');
});

it('waits while the storyboard is being made, and keeps what was typed', async () => {
  const { b, idea, rerender } = open(line());
  await fireEvent.input(screen.getByLabelText('Says'), { target: { value: 'It fell.' } });
  b.making = { state: 'running' } as never;
  flushSync();
  expect(send()).toBeDisabled();
  await rerender({ idea, line: line({ line: 1, n: 100, say: 'A boat.' }) }); // playing went on to another part
  expect(screen.getByLabelText('Says')).toHaveValue('A boat.');
  await rerender({ idea, line: line() });
  expect(screen.getByLabelText('Says')).toHaveValue('It fell.');
});

it('says what is wrong with the line and takes the source of a number', async () => {
  const { change } = open(line({ say: 'It fell by 42 metres.', problems: [odd] }));
  expect(screen.getByText('The number 42 is not in your idea. Look whether it is right, or say where it comes from.')).toBeVisible();
  await fireEvent.input(screen.getByLabelText('Where it comes from'), { target: { value: 'The log' } });
  await fireEvent.click(send());
  expect(change).toHaveBeenCalledWith('boat', 'idea', [{ do: 'say', line: 2, text: 'It fell by 42 metres.', source: 'The log' }], true);
});

it('does not offer other words for a recording of the person', () => {
  open(line({ record: 'own-0200-aa.mov' }));
  expect(screen.getByText('Your own recording plays here.')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
});

it.each(['Says', 'Where it comes from'])('keeps a new draft of %s typed during a save', async (label) => {
  const { idea, change, rerender } = open(line({ source: 'The log' }));
  let finish!: (value: unknown) => void;
  change.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const box = screen.getByLabelText(label);
  await fireEvent.input(box, { target: { value: label === 'Says' ? 'It fell.' : '' } });
  await fireEvent.click(send());
  await fireEvent.input(box, { target: { value: 'Another correction' } });
  const saved = line({ say: label === 'Says' ? 'It fell.' : 'The water went down.' });
  finish({ script: script(saved), making: { state: 'running' } });
  await waitFor(() => expect(idea.sending).toBe(false));
  await rerender({ idea, line: saved });
  expect(screen.getByLabelText(label)).toHaveValue('Another correction');
});
