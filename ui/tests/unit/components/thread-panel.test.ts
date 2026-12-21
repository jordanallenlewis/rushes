import { fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ThreadPanel from '../../../src/components/ThreadPanel.svelte';
import { app } from '../../../src/lib/app.svelte';
import type { ThreadMessage } from '../../../src/lib/types';

const at = '2026-12-21T00:00:00Z';
const saved: ThreadMessage[] = [
  { id: 'm1', from: 'you', text: 'no music', at },
  { id: 'm2', from: 'rushes', text: 'Changed: applied the note.', at, status: 'applied', rerun_from: 'audio' },
];

describe('ThreadPanel', () => {
  afterEach(() => vi.restoreAllMocks());

  it('shows the saved thread, sends a message and asks for the run it started', async () => {
    vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: saved });
    const say = vi.spyOn(app.client, 'say').mockResolvedValue({
      message: { id: 'm3', from: 'you', text: 'make it warmer', at },
      reply: { id: 'm4', from: 'rushes', text: 'NOT applied: …', at, status: 'noted' },
      rerun_from: null,
      next: null,
      run: { run_id: 'r1' } as never,
    });
    const onrun = vi.fn();
    render(ThreadPanel, { take: 't', profile: 'p', onrun });
    expect(await screen.findByText('no music')).toBeInTheDocument();
    expect(screen.getByText('Applied · re-runs from audio')).toBeInTheDocument();
    await fireEvent.input(screen.getByLabelText('Message to Rushes'), { target: { value: 'make it warmer' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByText('Not applied · kept as a note')).toBeInTheDocument();
    expect(say.mock.calls[0][1]).toMatchObject({ profile: 'p', text: 'make it warmer' });
    expect(screen.getAllByTestId('thread-message')).toHaveLength(4);
    expect(onrun).toHaveBeenCalledOnce();
  });

  it('has an empty and an error view, and the error retries', async () => {
    const load = vi.spyOn(app.client, 'thread').mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ messages: [] });
    render(ThreadPanel, { take: 't', profile: 'p' });
    expect(await screen.findByRole('alert')).toHaveTextContent('offline');
    await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText(/Say what to change/)).toBeInTheDocument();
    expect(load).toHaveBeenCalledTimes(2);
  });
});
