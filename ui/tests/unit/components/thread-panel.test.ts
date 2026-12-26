import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ThreadPanel from '../../../src/components/ThreadPanel.svelte';
import { app } from '../../../src/lib/app.svelte';
import { withPart } from '../../../src/lib/changes';
import { inOrder } from '../../../src/lib/live.svelte';
import { Session } from '../../../src/lib/session.svelte';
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
    const said = (text: string) => ({
      message: { id: 'm3', from: 'you' as const, text, at }, reply: { id: 'm4', from: 'rushes' as const, text: 'Done.', at },
      rerun_from: null, next: null, run: null,
    });

    it('lets the run see the earlier correction before chat and the new length after it', async () => {
      const caps = app.caps;
      app.caps = { ...caps, thread: true, live_edit: true, feedback: true };
      try {
        const s = new Session('take', 'p');
        const item = { id: 'caption:0123456789', rev: 'r1', t: 1, stage: 'captions' };
        const text = 'Meet me on Thursday.';
        const later = 'Meet me on Friday.';
        vi.spyOn(s.live, 'refresh').mockResolvedValue();
        vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
        const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({ rev: 'saved' });
        const say = vi.spyOn(app.client, 'say').mockResolvedValue({
          ...said(later), waiting: { id: 'w', state: 'waiting', kind: 'chat', say: later, why: null, result: null,
            changes: [{ decision: { id: item.id, action: 'change', text: later }, stage: 'captions', say: later, t: 1 }] },
        });
        s.edit((fb, changes) => ({ fb, changes: withPart(changes, item, 'rest', { text }, text) }));
        s.point = { id: item.id, at: 1 };
        render(ThreadPanel, { take: s.take, profile: s.profile, active: true, s });
        await screen.findByText(/Say what to change/);
        await write(`Change this caption to "${later}"`, 'Send');
        await screen.findByText('The run picks this up');
        s.edit((fb, changes) => ({ fb, changes: withPart(changes, item, 'time', { hold: 1.5 }, 'Caption lasts longer') }));
        expect(inOrder(s.live.requests, s.changes, {}, {})[0].fb).toEqual({ text: later, hold: 1.5 });
        await s.saveFeedback();
        expect(save).toHaveBeenCalledBefore(say);
        expect(save.mock.calls.map(([, , file]) => file.decisions)).toMatchObject([[{ text }], [{ text, hold: 1.5 }]]);
      } finally {
        app.caps = caps;
        sessionStorage.clear();
      }
    });

    it('counts a message from Send even when a hand edit arrives before the answer', async () => {
      const caps = app.caps;
      app.caps = { ...caps, thread: true, live_edit: true };
      try {
        const s = new Session('take', 'p');
        const id = 'caption:0123456789';
        vi.spyOn(s.live, 'refresh').mockResolvedValue();
        vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
        const clock = vi.spyOn(Date, 'now').mockReturnValue(10);
        vi.spyOn(app.client, 'say').mockImplementation(async () => {
          clock.mockReturnValue(20);
          s.edit((fb) => ({ fb, changes: [{ id, label: 'Shorter', fb: { hold: 1 } }] }));
          clock.mockReturnValue(30);
          return { ...said('Longer'), waiting: { id: 'w', state: 'waiting', kind: 'chat', say: 'Longer', why: null, result: null,
            changes: [{ decision: { id, action: 'change', hold: 2 }, stage: 'captions', say: 'Longer', t: 1 }] } };
        });
        render(ThreadPanel, { take: s.take, profile: s.profile, active: true, s });
        await screen.findByText(/Say what to change/);
        await write('Make this caption last two seconds', 'Send');
        await screen.findByText('The run picks this up');
        expect(s.ordered.live[0].fb).toEqual({ hold: 1 });
        expect(s.feedbackFile().decisions).toMatchObject([{ id, hold: 1 }]);
      } finally {
        app.caps = caps;
      }
    });

    it('keeps the message for retry if the earlier choices could not be saved', async () => {
      const caps = app.caps;
      app.caps = { ...caps, thread: true, live_edit: true, feedback: true };
      try {
        const s = new Session('take', 'p');
        s.edit((fb) => ({ fb, changes: [{ id: 'move:0123456789', label: 'Earlier', fb: { time: 1 } }] }));
        vi.spyOn(s, 'saveFeedback').mockResolvedValue(false);
        vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
        const say = vi.spyOn(app.client, 'say').mockResolvedValue(said('Done'));
        render(ThreadPanel, { take: s.take, profile: s.profile, active: true, s });
        await screen.findByText(/Say what to change/);
        await write('Remove this zoom', 'Send');
        expect(say).not.toHaveBeenCalled();
        expect(await screen.findByText('Your message is waiting because your changes could not be saved.')).toBeInTheDocument();
        expect(s.fb.dirty).toBe(true);
      } finally {
        app.caps = caps;
        sessionStorage.clear();
      }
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
      await vi.waitFor(() => expect(sessionStorage.getItem('rushes.waiting.t/p')).not.toContain('music'));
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
