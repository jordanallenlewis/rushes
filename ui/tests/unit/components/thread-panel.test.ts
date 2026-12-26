import { cleanup, fireEvent, render, screen, within } from '@testing-library/svelte';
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
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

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
    expect(screen.getByText('Applied · re-runs from the sound mix')).toBeInTheDocument();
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

  describe('messages that wait in line', () => {
    const write = async (value: string, button = 'Queue') => {
      await fireEvent.input(screen.getByLabelText('Message to Rushes'), { target: { value } });
      await fireEvent.click(screen.getByRole('button', { name: button }));
    };
    /** what this browser still has in line for the project */
    const inLine = () => Object.keys(localStorage).filter((k) => k.startsWith('rushes.waiting.t/p/'));
    /** the page goes away, not only the panel */
    const closePage = () => { window.dispatchEvent(new Event('pagehide')); };
    const said = (text: string) => ({
      message: { id: 'm3', from: 'you' as const, text, at }, reply: { id: 'm4', from: 'rushes' as const, text: 'Done.', at },
      rerun_from: null, next: null, run: null,
    });

    it('never brings a queued question to a different folder with the same project name', async () => {
      const { Session } = await import('../../../src/lib/session.svelte');
      const before = app.caps.thread;
      app.caps.thread = true;
      try {
        vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
        const open = (folder: string) => render(ThreadPanel, { take: 't', profile: 'p', active: true, s: new Session('t', 'p', folder + '/t') });
        const first = open('first');
        await screen.findByText(/Say what to change/);
        await write('No music');
        first.unmount();
        const other = open('second');
        expect(screen.queryByText('Queued')).toBeNull();
        other.unmount();
        open('first');
        expect(screen.getByText('Queued')).toBeTruthy();
      } finally { app.caps.thread = before; }
    });

    it('survive a reload in their order, and go out when the run has ended', async () => {
      vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
      const say = vi.spyOn(app.client, 'say').mockImplementation(async (_, body) => said(body.text) as never);
      const first = render(ThreadPanel, { take: 't', profile: 'p', active: true });
      await screen.findByText(/Say what to change/);
      await write('No music');
      await write('Bigger captions');
      await write('Could you cut the intro?', 'Queue');
      first.unmount();

      const { rerender } = render(ThreadPanel, { take: 't', profile: 'p', active: true });
      expect(screen.getAllByText('Queued')).toHaveLength(2);
      expect(screen.getByText('Do it or explain it?')).toBeInTheDocument();
      expect(say).not.toHaveBeenCalled();
      await rerender({ active: false });
      await vi.waitFor(() => expect(say.mock.calls.map(c => c[1].text)).toEqual(['No music', 'Bigger captions']));
      await vi.waitFor(() => expect(inLine()).toEqual([]));
      await fireEvent.click(screen.getByRole('button', { name: 'Neither' })); // or it is still asked the next time
    });

    it('stay with their own project and profile, and a cancelled one does not come back', async () => {
      vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
      const first = render(ThreadPanel, { take: 't', profile: 'p', active: true });
      await screen.findByText(/Say what to change/);
      await write('No music');
      const other = render(ThreadPanel, { take: 'other', profile: 'p', active: true });
      expect(other.container).not.toHaveTextContent('No music');
      other.unmount();
      await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
      first.unmount();
      render(ThreadPanel, { take: 't', profile: 'p', active: true });
      expect(screen.queryByText('No music')).toBeNull();
    });

    it('never go out twice when the page closed while one was being sent', async () => {
      const load = vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
      const say = vi.spyOn(app.client, 'say').mockReturnValue(new Promise(() => {}));
      const first = render(ThreadPanel, { take: 't', profile: 'p' });
      await screen.findByText(/Say what to change/);
      await write('No music', 'Send');
      await vi.waitFor(() => expect(say).toHaveBeenCalledOnce());
      closePage();
      first.unmount();

      // It did not arrive, as far as the conversation shows: the person decides.
      const second = render(ThreadPanel, { take: 't', profile: 'p' });
      expect(await screen.findByRole('button', { name: 'Send again' })).toBeInTheDocument();
      expect(say).toHaveBeenCalledOnce();
      second.unmount();

      // It arrived: it is shown once, as a message.
      load.mockResolvedValue({ messages: [{ id: 'm1', from: 'you', text: 'No music', at }] });
      render(ThreadPanel, { take: 't', profile: 'p' });
      expect(await screen.findByTestId('thread-message')).toHaveTextContent('No music');
      expect(screen.getAllByText('No music')).toHaveLength(1);
      expect(say).toHaveBeenCalledOnce();
    });

    it('are the same in every panel, and one of them sends each once', async () => {
      vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
      const say = vi.spyOn(app.client, 'say').mockImplementation(async (_, body) => said(body.text) as never);
      const one = render(ThreadPanel, { take: 't', profile: 'p', active: true });
      await screen.findByText(/Say what to change/);
      await write('No music');
      const two = render(ThreadPanel, { take: 't', profile: 'p', active: true });
      await vi.waitFor(() => expect(two.container).toHaveTextContent('No music'));
      await fireEvent.input(two.container.querySelector('textarea')!, { target: { value: 'Bigger captions' } });
      await fireEvent.click(within(two.container).getByRole('button', { name: 'Queue' }));
      await vi.waitFor(() => expect(one.container).toHaveTextContent('Bigger captions'));
      await Promise.all([one.rerender({ active: false }), two.rerender({ active: false })]);
      await vi.waitFor(() => expect(inLine()).toEqual([]));
      expect(say.mock.calls.map((c) => c[1].text)).toEqual(['No music', 'Bigger captions']);
      expect(one.container).not.toHaveTextContent('Queued');
      expect(two.container).not.toHaveTextContent('Queued');
    });

    it('that could not be sent ask in every panel, and one answer goes for all', async () => {
      vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
      const say = vi.spyOn(app.client, 'say').mockRejectedValueOnce(new Error('busy')).mockImplementation(async (_, body) => said(body.text) as never);
      const one = render(ThreadPanel, { take: 't', profile: 'p' });
      const two = render(ThreadPanel, { take: 't', profile: 'p' });
      await vi.waitFor(() => expect(screen.getAllByText(/Say what to change/)).toHaveLength(2));
      await fireEvent.input(one.container.querySelector('textarea')!, { target: { value: 'No music' } });
      await fireEvent.click(within(one.container).getByRole('button', { name: 'Send' }));
      await vi.waitFor(() => expect(screen.getAllByText('Could not send. Try again when the project is free.')).toHaveLength(2));
      expect(say).toHaveBeenCalledOnce();
      await fireEvent.click(screen.getAllByRole('button', { name: 'Try again' })[1]);
      await vi.waitFor(() => expect(inLine()).toEqual([]));
      expect(say).toHaveBeenCalledTimes(2);
      expect(two.container).not.toHaveTextContent('Try again');
      expect(one.container).not.toHaveTextContent('Try again');
    });
  });
});
