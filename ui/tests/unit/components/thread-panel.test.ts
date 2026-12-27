import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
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

describe('naming a style in the message', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  async function open(active = false) {
    vi.spyOn(app.client, 'thread').mockResolvedValue({ messages: [] });
    vi.spyOn(app.client, 'profiles').mockResolvedValue([
      { name: 'plain', description: 'Local' },
      { name: 'plain-spoken', description: 'Added from shared styles' },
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

  it('announces installed styles, filters and selects with the keyboard before sending', async () => {
    const { box, say, type, key } = await open();
    expect(app.client.profiles).not.toHaveBeenCalled();
    await type('Cut the intro in #');
    const list = await screen.findByRole('listbox', { name: 'Styles' });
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

  it('inserts at the caret, quotes spaces and removes the style without losing the request', async () => {
    const { box, say, type, key } = await open();
    await type('Cut #my please');
    box.setSelectionRange(7, 7);
    await fireEvent.click(box);
    await fireEvent.click(await screen.findByRole('option', { name: '#My cuts' }));
    expect(box).toHaveValue('Cut #"My cuts" please');
    expect(box.selectionStart).toBe('Cut #"My cuts"'.length);
    await fireEvent.click(screen.getByRole('button', { name: 'Remove style #My cuts' }));
    expect(box).toHaveValue('Cut please');
    expect(box).toHaveFocus();
    await type('Cut the intro in #pla');
    await key('Tab');
    await fireEvent.click(screen.getByRole('button', { name: 'Remove style #plain' }));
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
    expect(screen.queryByRole('button', { name: /Remove style/ })).toBeNull();
    await type('No music in #missing');
    expect(screen.getByRole('status')).toHaveTextContent('No matching styles');
    await key('Enter');
    expect(await screen.findByText('I can’t find #missing.')).toBeVisible();
    expect(say).toHaveBeenCalledOnce();
  });

  it('reads a pasted question without the style prefix, and never treats an embedded hash as a style', async () => {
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
    await fireEvent.click(await screen.findByRole('button', { name: 'Apply style' }));
    await vi.waitFor(() => expect(say).toHaveBeenCalledOnce());
    expect(say.mock.calls[0][1]).toMatchObject({ text: 'Apply #plain-spoken', profile: 'p', confirm_style: 'plain-spoken' });
  });
});
