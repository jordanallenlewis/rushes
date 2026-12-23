import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import examples from '../../../../tests/data/storyboard-edits.json';
import { BoardSession } from '../../../src/lib/boardSession.svelte';
import type { BoardAnswer } from '../../../src/lib/storyboard';
import AgentPanel from '../../../src/components/AgentPanel.svelte';
import { app } from '../../../src/lib/app.svelte';
import { autonomy } from '../../../src/lib/autonomy.svelte';
import type { RunSummary } from '../../../src/lib/runState';
import { Session } from '../../../src/lib/session.svelte';
import type { ThreadMessage } from '../../../src/lib/types';

const at = new Date().toISOString();
const saved: ThreadMessage[] = [];
const original = app.caps;
beforeEach(() => {
  app.caps = { ...original, thread: true, signoff: true, feedback: true };
  saved.length = 0;
  vi.spyOn(app.client, 'thread').mockImplementation(async () => ({ messages: saved.slice() }));
  vi.spyOn(app.client, 'say').mockImplementation(async (_, body) => {
    const message: ThreadMessage = { id: 'm' + (saved.length+1), text: body.text, from: 'you', at };
    const reply: ThreadMessage = { id: 'm' + (saved.length+2), text: body.mode === 'ask' ? 'A quieter opening.' : body.undo ? 'Undone.' : 'Changed the music.', from: 'rushes', at, undoable: body.mode === 'change' };
    saved.push(message, reply);
    return { message, reply, run: null, next: null, rerun_from: null };
  });
});
afterEach(() => { cleanup(); app.caps = original; autonomy.level = 'guided'; vi.restoreAllMocks(); });

function open() {
  const s = new Session('take', 'profile');
  vi.spyOn(s, 'loadFeedback').mockResolvedValue();
  const panel = render(AgentPanel, { s, summary: { kind: 'done' } as RunSummary });
  return { s, panel };
}

async function send(text: string) {
  const field = screen.getByLabelText('Message to Rushes');
  await fireEvent.input(field, { target: { value: text } });
  await fireEvent.keyDown(field, { key: 'Enter' });
}

it('queues with the original playhead and reads only after the run', async () => {
  const { s } = open();
  s.active = { state: 'running' } as never;
  s.point = { at: 17 };
  await send('Why here?');
  expect(await screen.findByText(/when the run ends/)).toBeVisible();
  expect(app.client.say).not.toHaveBeenCalled();
  s.point = { at: 22 };
  s.active = null;
  expect(await screen.findByText('A quieter opening.')).toBeVisible();
  expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ at: 17, mode: 'ask' }));
  await fireEvent.click(screen.getByLabelText(/Remove reference/));
  expect(s.point).toBeNull();
});

it('confirms expensive changes before writing and undoes a saved turn after remount', async () => {
  const { s, panel } = open();
  s.lastSecs = { render: 100 };
  vi.spyOn(app.client, 'parseDirection').mockResolvedValue({ changes: [], understood: false, message: '', via: null });
  await send('No music');
  expect(await screen.findByText(/about 2 min/)).toBeVisible();
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByText('Make change'));
  expect(await screen.findByText('Changed the music.')).toBeVisible();
  panel.unmount();
  open();
  await fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  expect(await screen.findByText('Undone.')).toBeVisible();
  expect(app.client.say).toHaveBeenLastCalledWith('take', expect.objectContaining({ mode: 'undo', undo: 'm2' }));
});

it('switches question frequency immediately and takes a free answer through the one box', async () => {
  const { s } = open();
  s.agent.uncertain = [{ id: 'intro', question: 'Which opening?', options: ['Short'], default: 'Short', assumption: true, stage: null, t: 1 }];
  expect(await screen.findByText(/I chose Short/)).toBeVisible();
  await fireEvent.change(screen.getByLabelText('How often to ask'), { target: { value: 'hands-on' } });
  expect(screen.getAllByRole('textbox')).toHaveLength(1);
  await fireEvent.click(screen.getByRole('button', { name: 'Something else…' }));
  expect(screen.getByPlaceholderText('Your answer')).toBe(screen.getByLabelText('Message to Rushes'));
  await send('Longer');
  await waitFor(() => expect(s.changes[0]?.label).toContain('Longer'));
  expect(screen.getByText(/You answered: Longer/)).toBeVisible();
  expect(screen.queryByPlaceholderText('Your answer')).toBeNull();
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.change(screen.getByLabelText('How often to ask'), { target: { value: 'hands-off' } });
  expect(screen.queryByRole('button', { name: 'Something else…' })).toBeNull();
});

it('says each decision in one message and asks about the unsure one inside its own message', async () => {
  const { s } = open();
  s.agent.decisions = [
    { id: 'b', choice: 'Push in to 108% at 0:21', why: 'tightens a long pause', rejected: [{ label: 'No push-in' }], confidence: 0.62, decision: 'move:21', stage: 'moves', t: 2, video_t: 21 },
    { id: 'a', choice: 'Keep the second attempt', why: 'the first one breaks off', rejected: [], confidence: 0.95, decision: null, stage: 'retakes', t: 1, video_t: 7 },
  ];
  expect(await screen.findByText('I kept the second attempt.')).toBeVisible();
  expect(screen.getByText('The first one breaks off.')).toBeVisible();
  expect(screen.getByText('Not sure about this one.')).toBeVisible();
  expect(screen.getByText('I pushed in a little at 0:21.')).toBeVisible();
  expect(screen.queryByText(/%/)).toBeNull();
  expect(screen.queryByText(/Worth a look/)).toBeNull();
  expect(screen.getByRole('button', { name: /The moment at 0:21/ })).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'No push-in' }));
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ text: 'No push-in', id: 'move:21', mode: 'change' })));
  await fireEvent.click(screen.getAllByRole('button', { name: /^Details: / }).at(-1)!);
  expect(screen.getByText(/How sure: unsure, 62%/)).toBeVisible();
});

it('asks once whether to do or explain a request phrased as a question', async () => {
  open();
  await send('Could you cut the intro?');
  expect(await screen.findByText('Do it or explain it?')).toBeVisible();
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByRole('button', { name: 'Explain it' }));
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ text: 'Could you cut the intro?', mode: 'ask' })));
});

it('uses the selected storyboard part and the existing board undo log', async () => {
  const { s } = open();
  const board = new BoardSession(app.client, s.take, s.profile);
  board.answer = { ...examples, state: 'ready', rev: 'abc', log: { start: {}, operations: [] } } as unknown as BoardAnswer;
  vi.spyOn(app.client, 'storyboardEdit').mockImplementation(() => new Promise(() => {}));
  s.board = board;
  const part = board.now!.parts.find(p => p.keep)!;
  s.point = { at: part.from, part: part.id, label: board.names[part.id] };
  await send('Remove this');
  const undo = await screen.findByRole('button', { name: 'Undo' });
  expect(board.now!.parts.find(p => p.id === part.id)?.keep).toBe(false);
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(undo);
  expect(board.now!.parts.find(p => p.id === part.id)?.keep).toBe(true);
});

it('leaves the reader in place when the log grows', async () => {
  let resize = () => {};
  vi.stubGlobal('ResizeObserver', class {
    constructor(cb: () => void) { resize = cb; }
    observe() {}
    disconnect() {}
  });
  try {
    open();
    const box = screen.getByRole('log').parentElement!;
    Object.defineProperties(box, { scrollHeight: { value: 900 }, clientHeight: { value: 300 } });
    box.scrollTop = 120;
    await fireEvent.scroll(box);
    await send('Why?');
    await screen.findByText('A quieter opening.');
    resize();
    expect(box.scrollTop).toBe(120);
    expect(await screen.findByRole('button', { name: 'New' })).toBeVisible();
  } finally { vi.unstubAllGlobals(); }
});
