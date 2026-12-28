import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import ThreadPanel from '../../../src/components/ThreadPanel.svelte';
import { app } from '../../../src/lib/app.svelte';
import { appendPair } from '../../../src/lib/thread';
import type { ThreadMessage } from '../../../src/lib/types';

const answer: ThreadMessage = { id: 'm2', from: 'rushes', text: 'Cut: filler word.', at: '2026-01-01T00:00:01Z', offer: { say: 'Put back “um”', state: 'open' } };
afterEach(cleanup);
beforeEach(() => {
  sessionStorage.clear();
  vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [structuredClone(answer)] });
});

it('takes a suggestion by the answer it came with, never by its words alone', async () => {
  const say = vi.spyOn(app.client, 'say').mockResolvedValue({
    message: { id: 'm3', from: 'you', text: 'Put back “um”', at: '2026-01-01T00:00:02Z' },
    reply: { id: 'm4', from: 'rushes', text: 'Changed: Put back “um”.', status: 'applied', undoable: true, at: '2026-01-01T00:00:03Z' }, rerun_from: 'cut', next: null, run: null,
  } as never);
  render(ThreadPanel, { props: { take: 't', profile: 'p' } });
  await fireEvent.click(await screen.findByRole('button', { name: 'Do it: Put back “um”' }));
  await waitFor(() => expect(say).toHaveBeenCalledWith('t', expect.objectContaining({ mode: 'accept', offer: 'm2' })));
  expect(await screen.findByText('Done: put back “um”.')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^Do it/ })).toBeNull();
});

it('a no is only recorded', async () => {
  const say = vi.spyOn(app.client, 'say').mockResolvedValue({ message: null, reply: { ...answer, offer: { say: 'Put back “um”', state: 'left' } }, rerun_from: null, next: null, run: null } as never);
  render(ThreadPanel, { props: { take: 't2', profile: 'p' } });
  await fireEvent.click(await screen.findByRole('button', { name: 'Leave it: Put back “um”' }));
  expect(await screen.findByText('Left as it is.')).toBeInTheDocument();
  expect(say).toHaveBeenCalledTimes(1);
  expect(screen.getAllByTestId('thread-message')).toHaveLength(1);
});

it('a project that cannot be written shows the suggestion without buttons', async () => {
  render(ThreadPanel, { props: { take: 't3', profile: 'p', readOnly: true } });
  await screen.findByText(/I can change it/);
  expect(screen.queryByRole('button', { name: /^(Do it|Leave it)/ })).toBeNull();
});

it('puts a changed answer in the place of the old one', () => {
  const left = { ...answer, offer: { say: 'x', state: 'left' as const } };
  expect(appendPair([answer], null, left)).toEqual([left]);
});
