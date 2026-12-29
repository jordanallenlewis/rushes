import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ThreadPanel from '../../../src/components/ThreadPanel.svelte';
import { autonomy } from '../../../src/lib/autonomy.svelte';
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

  it.each([[true, 65], [true, null], [false, null]] as const)('checks the Hands-off run (held %s, estimate %s)', async (held, duration) => {
    const caps = app.caps;
    const level = autonomy.level;
    app.caps = { ...caps, thread: true, signoff: true };
    autonomy.set('hands-off');
    try {
      vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
      const say = vi.spyOn(app.client, 'say').mockReturnValue(new Promise(() => {}));
      const parse = vi.spyOn(app.client, 'parseDirection').mockImplementation(async (_, __, body) => ({
        changes: [{ stage: 'cut', say: 'Remove this' }], understood: true, effect: { seconds: body.no_signoff ? duration : 5 },
      } as never));
      vi.spyOn(app.client, 'reviewPack').mockRejectedValue(new Error());
      const run = { order: ['cut', 'scan'], stages: {}, waitsFor: held ? { waits_for: 'signoff', group: 'cut' } : null };
      const s = { run, lastSecs: { cut: held ? 4 : 70, scan: 1 } } as never;
      render(ThreadPanel, { take: `take-${held}-${duration}`, profile: 'p', s });
      await screen.findByText(/Say what to change/);
      await fireEvent.input(screen.getByLabelText('Message to Rushes'), { target: { value: 'Remove this' } });
      await fireEvent.click(screen.getByRole('button', { name: 'Send' }));
      await vi.waitFor(() => expect(parse.mock.calls[0]?.[2]).toMatchObject({ no_signoff: true }));
      expect(await screen.findByRole('button', { name: 'Make change' })).toBeVisible();
      if (duration === null) expect(screen.queryByText(/about .* min/)).toBeNull();
      expect(say).not.toHaveBeenCalled();
    } finally {
      autonomy.set(level);
      app.caps = caps;
    }
  });

  it('has an empty and an error view, and the error retries', async () => {
    const load = vi.spyOn(app.client, 'thread').mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ messages: [] });
    render(ThreadPanel, { take: 't', profile: 'p' });
    expect(await screen.findByRole('alert')).toHaveTextContent('offline');
    await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText(/Say what to change/)).toBeInTheDocument();
    expect(load).toHaveBeenCalledTimes(2);
  });

  it('offers a selected caption direction without needing to type it', async () => {
    const caps = app.caps;
    app.caps = { ...caps, thread: true };
    try {
      vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
      const s = { point: { at: 1, id: 'caption:a' }, run: { order: [] }, lastSecs: {} } as never;
      render(ThreadPanel, { s, take: 't', profile: 'p' });
      await fireEvent.click(await screen.findByRole('button', { name: 'Put the captions at the top' }));
      expect(screen.getByLabelText('Message to Rushes')).toHaveValue('Put the captions at the top');
    } finally {
      app.caps = caps;
    }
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

it('offers the missing face model with the caption reply', async () => {
  const caps = app.caps;
  app.caps = { ...caps, readiness: true };
  try {
    vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [
      { ...saved[1], text: 'Changed: Put the captions at the top. The face model was missing. Check that nobody is covered.' },
    ] });
    const check = vi.spyOn(app.client, 'readiness').mockResolvedValue({
      parts: [{ id: 'yunet', name: 'Face detection', size: 232589, licence: 'MIT', download: true }],
      tasks: [{ id: 'face', name: 'Find faces', state: 'missing', missing: ['yunet'] }],
    });
    render(ThreadPanel, { take: 't', profile: 'p' });
    await fireEvent.click(await screen.findByRole('button', { name: 'Download face model' }));
    expect(check).toHaveBeenCalledWith('local', ['yunet']);
  } finally { app.caps = caps; cleanup(); vi.restoreAllMocks(); }
});
