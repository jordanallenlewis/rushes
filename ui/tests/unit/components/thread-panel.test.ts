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

describe('naming a taste in the message', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  async function open(active = false) {
    vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
    vi.spyOn(app.client, 'profiles').mockResolvedValue([
      { name: 'plain', description: 'Local' },
      { name: 'plain-spoken', description: 'Added from shared tastes' },
      { name: 'My cuts', description: '' },
    ]);
    const say = vi.spyOn(app.client, 'say').mockImplementation(async (_, body) => ({
      message: { id: 'm1', from: 'you', text: body.text, at },
      reply: { id: 'm2', from: 'rushes', text: body.text.includes('#missing') ? 'I can’t find #missing.' : 'I used #plain-spoken.', at },
      rerun_from: null, next: null, run: null,
    }));
    const panel = render(ThreadPanel, { take: 't', profile: 'p', active });
    await screen.findByText(/Say what to change/);
    const box = screen.getByRole('textbox', { name: 'Message to Rushes' }) as HTMLTextAreaElement;
    box.focus();
    const type = (value: string) => fireEvent.input(box, { target: { value } });
    const key = (key: string) => fireEvent.keyDown(box, { key });
    return { box, say, type, key, panel };
  }

  it('announces installed tastes, filters and selects with the keyboard before sending', async () => {
    const { box, say, type, key } = await open();
    expect(app.client.profiles).not.toHaveBeenCalled();
    await type('Cut the intro in #');
    const list = await screen.findByRole('listbox', { name: 'Tastes' });
    expect(box).toHaveAttribute('aria-controls', list.id);
    expect(box).toHaveAttribute('aria-autocomplete', 'list');
    expect(screen.getByRole('status')).toHaveTextContent('3 available');
    await type('Cut the intro in #pla');
    expect(screen.getAllByRole('option')).toHaveLength(2);
    await key('ArrowDown');
    const active = screen.getByRole('option', { selected: true });
    expect(active).toHaveTextContent('#plain-spoken');
    expect(box).toHaveAttribute('aria-activedescendant', active.id);
    await key('Enter');
    expect(say).not.toHaveBeenCalled();
    expect(box).toHaveValue('Cut the intro in #plain-spoken');
    expect(box).toHaveFocus();
    expect(box).not.toHaveAttribute('aria-activedescendant');
    expect(screen.queryByRole('listbox')).toBeNull();
    await key('Enter');
    expect(await screen.findByText('I used #plain-spoken.')).toBeVisible();
    expect(say).toHaveBeenCalledWith('t', expect.objectContaining({ mode: 'change', text: 'Cut the intro in #plain-spoken', profile: 'p' }));
    expect(app.client.profiles).toHaveBeenCalledOnce();
  });

  it('inserts at the caret, quotes spaces and removes the taste without losing the request', async () => {
    const { box, say, type, key } = await open();
    await type('Cut #my please');
    box.setSelectionRange(7, 7);
    await fireEvent.click(box);
    await fireEvent.click(await screen.findByRole('option', { name: '#My cuts' }));
    expect(box).toHaveValue('Cut #"My cuts" please');
    expect(box.selectionStart).toBe('Cut #"My cuts"'.length);
    await fireEvent.click(screen.getByRole('button', { name: 'Remove taste #My cuts' }));
    expect(box).toHaveValue('Cut please');
    expect(box).toHaveFocus();
    await type('Cut the intro in #pla');
    await key('Tab');
    await fireEvent.click(screen.getByRole('button', { name: 'Remove taste #plain' }));
    expect(box).toHaveValue('Cut the intro');
    await key('Enter');
    await vi.waitFor(() => expect(say).toHaveBeenCalledOnce());
    expect(say.mock.calls[0][1]).toMatchObject({ text: 'Cut the intro', profile: 'p' });
    expect(say.mock.calls[0][1]).not.toHaveProperty('confirm_style');
  });

  it('closes with Escape, allows deletion, and shows the plain reply for an unknown name', async () => {
    const { box, say, type, key } = await open();
    await type('Cut the intro in #');
    await screen.findByRole('listbox');
    await key('Escape');
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(box).toHaveValue('Cut the intro in #');
    await type('No music');
    expect(screen.queryByRole('button', { name: /Remove taste/ })).toBeNull();
    await type('No music in #missing');
    expect(screen.getByRole('status')).toHaveTextContent('No matching tastes');
    await key('Enter');
    expect(await screen.findByText('I can’t find #missing.')).toBeVisible();
    expect(say).toHaveBeenCalledOnce();
  });

  it('reads a pasted question without the taste prefix, and never treats an embedded hash as a taste', async () => {
    const { type, key, say } = await open();
    await type('Why C#');
    expect(app.client.profiles).not.toHaveBeenCalled();
    await type('#plain-spoken, Why this cut');
    await key('Enter');
    await vi.waitFor(() => expect(say).toHaveBeenCalledOnce());
    expect(say.mock.calls[0][1]).toMatchObject({ mode: 'ask', text: '#plain-spoken, Why this cut' });
  });

  it('honours a confirmation returned by the server when the list is unavailable', async () => {
    const { type, say, box } = await open();
    vi.mocked(app.client.profiles).mockRejectedValue(new Error('offline'));
    say.mockResolvedValueOnce({ confirm_style: 'plain', run: null, next: null });
    await type('Use #plain');
    await fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByText(/Apply #plain to the whole project/)).toBeVisible();
    expect(screen.getByTestId('agent-question')).toHaveFocus();
    expect(screen.queryByTestId('thread-message')).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(box).toHaveFocus();
    expect(say).toHaveBeenCalledOnce();
    expect(say.mock.calls[0][1]).not.toHaveProperty('confirm_style');
  });

  it('asks even with no time estimate, allows cancel, and binds approval to one queued request', async () => {
    const { type, say, panel } = await open(true);
    await type('Use #plain-spoken for the whole project');
    await fireEvent.click(screen.getByRole('button', { name: 'Queue' }));
    await panel.rerender({ active: false });
    expect(await screen.findByText(/Apply #plain-spoken to the whole project/)).toBeVisible();
    await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(say).not.toHaveBeenCalled();
    await type('Apply #plain-spoken');
    await fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await fireEvent.click(await screen.findByRole('button', { name: 'Apply taste' }));
    await vi.waitFor(() => expect(say).toHaveBeenCalledOnce());
    expect(say.mock.calls[0][1]).toMatchObject({ text: 'Apply #plain-spoken', profile: 'p', confirm_style: 'plain-spoken' });
  });
});
