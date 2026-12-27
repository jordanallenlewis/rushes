import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ThreadPanel from '../../../src/components/ThreadPanel.svelte';
import { app } from '../../../src/lib/app.svelte';
import { readWaiting } from '../../../src/lib/conversation';
import type { ThreadMessage } from '../../../src/lib/types';

const at = '2026-12-21T00:00:00Z';
const saved: ThreadMessage[] = [
  { id: 'm1', from: 'you', text: 'no music', at },
  { id: 'm2', from: 'rushes', text: 'Changed: applied the note.', at, status: 'applied', rerun_from: 'audio' },
];

describe('ThreadPanel', () => {
  afterEach(() => { cleanup(); localStorage.clear(); vi.restoreAllMocks(); });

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
    const said = (text: string) => ({
      message: { id: 'm3', from: 'you' as const, text, at }, reply: { id: 'm4', from: 'rushes' as const, text: 'Done.', at },
      rerun_from: null, next: null, run: null,
    });

    it('shows messages already queued on the server without submitting them twice', async () => {
      vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [], waiting: [
        { id: 'w1', state: 'waiting', say: 'Shorten the intro' }, { id: 'w2', state: 'done', say: 'Make the music quieter' },
      ] });
      const say = vi.spyOn(app.client, 'say');
      const props = { take: 't', profile: 'p', active: true };
      const first = render(ThreadPanel, props);
      expect(await screen.findByText('Shorten the intro')).toBeVisible();
      expect(screen.queryByText('Make the music quieter')).toBeNull();
      first.unmount();
      render(ThreadPanel, props);
      await screen.findByText('The run picks this up');
      expect(screen.getAllByText('Shorten the intro')).toHaveLength(1);
      expect(say).not.toHaveBeenCalled();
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
      await vi.waitFor(() => expect(readWaiting('t', 'p').queue).toEqual([]));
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
  });
});

describe('the conversation after building', () => {
  const caps = app.caps;
  afterEach(() => { cleanup(); app.caps = caps; vi.restoreAllMocks(); localStorage.clear(); });
  const id = 'cut:0123456789', rev = '12345678';
  async function edit() {
    const { Session } = await import('../../../src/lib/session.svelte');
    const s = new Session('t', 'p');
    s.point = { at: 0, part: 'beat:0123456789', id };
    vi.spyOn(s, 'loadFeedback').mockResolvedValue();
    app.caps = { ...app.caps, thread: true };
    return s;
  }

  it.each(['Remove the last sentence', 'Make the captions bigger', 'No music'])('sends %s with a rendered selection', async text => {
    const s = await edit();
    vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
    const send = vi.spyOn(app.client, 'say').mockResolvedValue({ message: saved[0], reply: saved[1] } as never);
    render(ThreadPanel, { s, take: 't', profile: 'p' });
    await screen.findByText(/Say what to change/);
    await fireEvent.input(screen.getByLabelText('Message to Rushes'), { target: { value: text } });
    await fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(send).toHaveBeenCalledExactlyOnceWith('t', expect.objectContaining({ id, text }));
  });

  it('keeps both sentence choices on a single piece and can undo just the second', async () => {
    const s = await edit();
    const picks = ['That is the whole idea.', 'Thanks for watching.'].map((text, sid) => ({ text, sid, id, rev }));
    vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [{ ...saved[1], picks }] });
    s.review = { list: [{ id, rev }], pick: vi.fn() } as never;
    render(ThreadPanel, { s, take: 't', profile: 'p' });
    for (const pick of picks) await fireEvent.click(await screen.findByRole('button', { name: pick.text }));
    expect(s.feedbackFile().decisions).toMatchObject([{ id, rev, sids: [0, 1] }]);
    expect(screen.getByRole('button', { name: picks[0].text })).toBeDisabled();
    s.undo();
    expect(s.feedbackFile().decisions).toMatchObject([{ id, rev, sid: 0 }]);
  });
});
