import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import examples from '../../../../tests/data/storyboard-edits.json';
import talked from '../../../../tests/data/storyboard-strategy.json';
import type { Change } from '../../../src/lib/editLog';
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
    const message: ThreadMessage = { id: 'm' + (saved.length+1), text: body.words ?? body.text, from: 'you', at };
    const reply: ThreadMessage = { id: 'm' + (saved.length+2), text: body.mode === 'ask' ? 'A quieter opening.' : body.undo ? 'Undone.' : 'Changed the music.', from: 'rushes', at, undoable: body.mode === 'change' };
    saved.push(message, reply);
    return { message, reply, run: null, next: null, rerun_from: null };
  });
});
afterEach(() => { cleanup(); app.caps = original; autonomy.set('guided'); vi.restoreAllMocks(); });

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

it('queues changes with Cancel but sends questions immediately past them', async () => {
  const { s } = open();
  s.active = { state: 'running' } as never;
  expect(await screen.findByText('Changes wait until this run ends')).toBeVisible();
  expect(screen.getByText('Queue')).toBeDisabled();
  await send('No music');
  s.point = { at: 17 };
  await send('Why here?');
  expect(await screen.findByText('A quieter opening.')).toBeVisible();
  expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ at: 17, mode: 'ask' }));
  await fireEvent.click(screen.getByText('Cancel'));
  s.active = null;
  await send('Why?');
  await waitFor(() => expect(app.client.say).toHaveBeenCalledTimes(2));
  expect(saved.map(m => m.text)).not.toContain('No music');
});

it('confirms expensive changes before writing and undoes a saved turn after remount', async () => {
  const { s, panel } = open();
  s.lastSecs = { render: 100 };
  vi.spyOn(app.client, 'parseDirection').mockResolvedValue({ changes: [], understood: false, message: '', via: null });
  await send('No music');
  expect(await screen.findByText(/about 2 min/)).toBeVisible();
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByRole('button', { name: 'Go ahead' }));
  expect(await screen.findByText('Changed the music.')).toBeVisible();
  panel.unmount();
  open();
  await fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  expect(await screen.findByText('Undone.')).toBeVisible();
  expect(app.client.say).toHaveBeenLastCalledWith('take', expect.objectContaining({ mode: 'undo', undo: 'm2' }));
});

it('answers a place that would cover a face at once, without asking for minutes', async () => {
  const { s } = open();
  s.lastSecs = { render: 100 };
  vi.spyOn(app.client, 'parseDirection').mockResolvedValue({ changes: [], understood: false, refused: true, message: 'NOT applied: at the top', via: 'rules' });
  await send('Move the captions to the top');
  await waitFor(() => expect(app.client.say).toHaveBeenCalledTimes(1));
  expect(screen.queryByText(/about 2 min/)).toBeNull();
});

it('switches question frequency immediately and takes a free answer through the one box', async () => {
  const { s } = open();
  s.agent.uncertain = [{ id: 'intro', question: 'Which opening?', options: ['Short', 'Full'], default: 'Short', assumption: true, stage: null, t: 1 }];
  expect(await screen.findByText(/I chose “Short”/)).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: /^How often to ask/ }));
  await fireEvent.click(screen.getByRole('radio', { name: 'Hands-on' }));
  expect(screen.getAllByRole('textbox')).toHaveLength(1);
  expect(screen.getByPlaceholderText('Ask or request a change')).toBeVisible();
  await fireEvent.click(screen.getByText('Write another answer'));
  await send('Longer');
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ mode: 'change', words: 'Longer', text: 'Opening: longer, instead of short' })));
  await fireEvent.click(screen.getByRole('radio', { name: 'Hands-off' }));
  expect(screen.queryByRole('button', { name: 'Something else…' })).toBeNull();
});

it('says each decision in one message and asks about the unsure one inside its own message', async () => {
  const { s } = open();
  s.agent.decisions = [
    { id: 'b', choice: 'Push in to 108% at 0:21', why: 'tightens a long pause', rejected: [{ label: 'No push-in' }], confidence: 0.62, decision: 'move:7a2f10c3d4', stage: 'moves', t: 2, video_t: 21 },
    { id: 'a', choice: 'Keep the second attempt', why: 'the first one breaks off', rejected: [{ label: 'First take' }], confidence: 0.95, decision: null, stage: 'retakes', t: 1, video_t: 7 },
  ];
  expect(await screen.findByText('I kept the second take because the first take ended early.')).toBeVisible();
  expect(screen.getByTestId('agent-question')).toHaveTextContent('Does the slight zoom at 0:21 help?');
  await fireEvent.click(screen.getByRole('button', { name: /^Details: / }));
  expect(screen.getByText(/How sure: unsure, 62%/)).toBeVisible();
  expect(screen.queryByText(/Worth a look/)).toBeNull();
  expect(screen.getByRole('button', { name: /Preview at 0:21/ })).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Remove zoom' }));
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ text: 'Remove zoom at 0:21', id: 'move:7a2f10c3d4', mode: 'change' })));
});

it('asks once whether to do or explain a request phrased as a question', async () => {
  open();
  await send('Could you cut the intro?');
  expect(await screen.findByText('Do it or explain it?')).toBeVisible();
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByRole('button', { name: 'Explain it' }));
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ text: 'Could you cut the intro?', mode: 'ask' })));
});

it.each([
  ['Title:', 'Episode #1'],
  ['Call it', 'Spring #vlog'],
  ['Change the title to', '#"My cuts" #2'],
])('keeps hashes in the storyboard title for %s %s', async (prefix, title) => {
  const { s } = open();
  const board = new BoardSession(app.client, s.take, s.profile);
  board.answer = { ...examples, state: 'ready', rev: 'abc', log: { start: {}, operations: [] } } as unknown as BoardAnswer;
  vi.spyOn(app.client, 'storyboardEdit').mockImplementation(() => new Promise(() => {}));
  vi.spyOn(app.client, 'profiles').mockResolvedValue([{ name: 'vlog', description: '' }]);
  s.board = board;
  await send(prefix + ' ' + title);
  await waitFor(() => expect(board.now!.title).toBe(title));
  expect(app.client.say).not.toHaveBeenCalled();
  expect(app.client.profiles).not.toHaveBeenCalled();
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

it('keeps the storyboard shown when typing began and undoes the whole reply on it', async () => {
  const { s } = open();
  const board = new BoardSession(app.client, s.take, s.profile);
  board.answer = { ...examples, state: 'ready', rev: 'abc', log: { start: {}, operations: [] } } as unknown as BoardAnswer;
  const refresh = vi.spyOn(board, 'refresh').mockResolvedValue();
  const undo = vi.spyOn(s, 'undoOnBoard').mockImplementation(() => {});
  s.board = board;
  const text = 'Leave out part 2 and open with part 3';
  const field = screen.getByLabelText('Message to Rushes');
  await fireEvent.input(field, { target: { value: text } });
  board.answer = { ...board.answer, rev: 'new' };
  vi.mocked(app.client.say).mockResolvedValueOnce({
    message: { id: 'm1', from: 'you', text, at },
    reply: { id: 'm2', from: 'rushes', text: 'Storyboard updated.', at, op: 'one' },
    run: null, next: null, rerun_from: null,
  });
  await fireEvent.keyDown(field, { key: 'Enter' });
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({
    text, mode: 'change', id: 'board:', board: { rev: 'abc', ops: 0 },
  })));
  expect(refresh).toHaveBeenCalled();
  await fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  expect(undo).toHaveBeenCalledWith('one');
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
    Object.defineProperties(box, { scrollHeight: { value: 900, writable: true }, clientHeight: { value: 300 } });
    resize();
    expect(box.scrollTop).toBe(900);
    box.scrollTop = 120;
    await fireEvent.scroll(box);
    Object.defineProperty(box, 'scrollHeight', { value: 950 });
    await send('Why?');
    await screen.findByText('A quieter opening.');
    resize();
    expect(box.scrollTop).toBe(120);
    expect(await screen.findByRole('button', { name: 'New' })).toBeVisible();
  } finally { vi.unstubAllGlobals(); }
});

const captions = { id: 'style', question: 'Caption every sentence, or only the key lines?', default: 'Every sentence', options: ['Every sentence', 'Key lines only'], assumption: false, stage: 'captions', t: 3 };
const zoom = { id: 'd3', choice: 'Push in to 108% at 0:21', why: 'technical reason 123', confidence: 0.62, video_t: 21, decision: 'move:7a2f10c3d4', rejected: [], stage: 'moves', t: 2 };

it('keeps the question optional and sends just the selected answer through confirmation', async () => {
  const { s } = open();
  s.active = { state: 'running' } as never;
  s.lastSecs = { render: 90 };
  vi.spyOn(app.client, 'parseDirection').mockResolvedValue({ changes: [], understood: true, message: '', via: 'rules' });
  s.agent.decisions = [zoom];
  s.agent.uncertain = [captions];
  const log = screen.getByRole('log');
  expect(await screen.findByText(/Optional, 1 of 2/)).toHaveTextContent("I'll keep working.");
  expect(screen.queryByText('Answering: Captions')).toBeNull();
  await send('Make the opening shorter');
  expect(log.lastElementChild).toHaveTextContent('Which lines should have captions?');
  await fireEvent.click(screen.getByText('Cancel'));
  await send('KEY lines only!');
  expect(log).toHaveTextContent('Optional, 2 of 2');
  expect(app.client.say).not.toHaveBeenCalled();
  s.active = null;
  await fireEvent.click(await screen.findByText('Make change'));
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({
    mode: 'change', text: 'Captions: key lines only, instead of every sentence', words: 'KEY lines only!',
  })));
  expect(log).toHaveTextContent('KEY lines only!');
  expect(log).not.toHaveTextContent('instead of');
  expect(s.fb.dirty).toBe(false);
});

it('saves a note only when the conversation capability is absent', async () => {
  app.caps.thread = false;
  vi.spyOn(app.client, 'saveFeedback').mockResolvedValue(undefined as never);
  const { s } = open();
  s.agent.uncertain = [captions];
  await fireEvent.click(await screen.findByText('Key lines only'));
  expect(await screen.findByText('Saved as a note. The video has not changed.')).toBeVisible();
  expect(app.client.saveFeedback).toHaveBeenCalledOnce();
  expect(s.feedbackFile().text).toContain('Captions: key lines only');
  expect(app.client.say).not.toHaveBeenCalled();
});

it('offers supported edits instead of questions when no service is available, and waits for Send', async () => {
  app.caps.ai_services = true;
  vi.spyOn(app.client, 'aiServices').mockResolvedValue({
    provider: 'auto', none: { in_use: false }, local: { in_use: false }, routing: { available: [] },
  } as never);
  const { s } = open();
  s.run.stages.captions = { name: 'captions' } as never;
  const field = await screen.findByPlaceholderText('Request a change');
  expect(field).toHaveAccessibleDescription('Adjust captions, music and pauses without AI. For questions, choose a service in Settings.');
  expect(screen.queryByText('How did you place the captions?')).toBeNull();
  expect(screen.getByRole('button', { name: 'No music' })).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Bigger captions' }));
  expect(field).toHaveFocus();
  expect(field).toHaveValue('Bigger captions');
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.keyDown(field, { key: 'Enter' });
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ mode: 'change', text: 'Bigger captions' })));
  expect(field).toHaveAccessibleDescription(/without AI/);
  expect(screen.queryByRole('button', { name: 'No music' })).toBeNull();
});

it('shows storyboard commands when the profile has AI off and only suggests parts that exist', async () => {
  app.caps.ai_services = true;
  vi.spyOn(app.client, 'aiServices').mockResolvedValue({ own: true, provider: 'none', none: { in_use: true } } as never);
  const { s } = open();
  const board = new BoardSession(app.client, s.take, s.profile);
  board.answer = { ...examples, state: 'ready', rev: 'abc', log: { start: {}, operations: [] } } as unknown as BoardAnswer;
  s.board = board;
  const field = await screen.findByPlaceholderText('Request a change');
  expect(field).toHaveAccessibleDescription('Move or remove parts and change the title without AI. For questions, choose a service in the Taste Library.');
  expect(screen.getByRole('button', { name: 'Leave out part 2' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Open with part 2' })).toBeVisible();
  board.answer = { ...board.answer, board: { ...board.answer.board, beats: board.answer.board.beats.slice(0, 1) } };
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Open with part 2' })).toBeNull());
  expect(screen.queryByRole('button', { name: 'Leave out part 2' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'No music' })).toBeNull();
});

it('suggestions fill and focus the box, never overwrite a draft or send, and hide for a point and a queued turn', async () => {
  const { s } = open();
  const field = screen.getByLabelText('Message to Rushes');
  s.run.stages.cut = { name: 'cut' } as never;
  const example = 'Make the opening shorter';
  await fireEvent.click(await screen.findByRole('button', { name: example }));
  expect(field).toHaveFocus();
  expect(field).toHaveValue(example);
  expect(app.client.say).not.toHaveBeenCalled();
  expect(screen.queryByText('Bigger captions')).toBeNull();
  s.agent.uncertain = [captions];
  await screen.findByTestId('agent-question');
  expect(field).toHaveValue(example);
  expect(screen.queryByText('Answering: Captions')).toBeNull();
  s.agent.uncertain = [];
  await fireEvent.input(field, { target: { value: '' } });
  await screen.findByText(example);
  s.point = { at: 7 };
  await screen.findByText('About 0:07');
  expect(screen.queryByText('Bigger captions')).toBeNull();
  s.active = { state: 'running' } as never;
  await send('Shorten this');
  expect(screen.queryByText('Bigger captions')).toBeNull();
});

it('keeps current values locally without requests or votes', async () => {
  const { s } = open();
  s.agent.uncertain = [captions];
  s.agent.decisions = [zoom];
  await send('Every sentence.');
  expect(await screen.findByText('Kept: every sentence')).toBeVisible();
  await fireEvent.click(screen.getByText('Keep zoom'));
  expect(screen.getByText('Kept: zoom')).toBeVisible();
  expect(s.fb.dirty).toBe(false);
  expect(app.client.say).not.toHaveBeenCalled();
});

it('cancels a queued removal and uses the server undo for a delivered change', async () => {
  const { s } = open();
  s.active = { state: 'running' } as never;
  s.agent.decisions = [zoom];
  await fireEvent.click(await screen.findByText('Remove zoom'));
  expect(screen.getByText('Queued')).toBeVisible();
  expect(screen.queryByText('Keep zoom')).toBeNull();
  await fireEvent.click(screen.getByText('Cancel'));
  expect(screen.getByText('Keep zoom')).toBeVisible();
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByText('Remove zoom'));
  s.active = null;
  await waitFor(() => expect(saved).toHaveLength(2));
  await fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  await waitFor(() => expect(app.client.say).toHaveBeenLastCalledWith('take', expect.objectContaining({ mode: 'undo', undo: 'm2' })));
  expect(await screen.findByText('Undone.')).toBeVisible();
});

it('shows the preview inside a sheet, preserves answer mode and exposes unfamiliar reasons only in Details', async () => {
  const s = new Session('take', 'profile');
  s.agent.decisions = [zoom];
  render(AgentPanel, { s, onclose: vi.fn(), summary: { kind: 'done' } as RunSummary });
  expect(screen.queryByText(zoom.why)).toBeNull();
  await fireEvent.click(screen.getByText('Preview at 0:21'));
  expect(screen.getByRole('img', { name: 'Preview at 0:21' })).toHaveAttribute('src', expect.stringContaining('at=21.000'));
  expect(s.point).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: /^Details:/ }));
  expect(screen.getByText(zoom.why)).toBeVisible();
  await send('Keep zoom');
  expect(screen.getByText('Kept: zoom')).toBeVisible();
});

function talk(step = 'nothing decided', offered: () => unknown = () => null) {
  const s = open().s;
  const board = new BoardSession(app.client, s.take, s.profile);
  const at = (name: string) => talked.cases.find(c => c.name === name)!;
  const answer = (name: string, operations: unknown[]) => ({
    ...examples, board: talked.board, state: 'ready', stamp: name, rev: 'abc', newest: 'abc', making: null, files: {},
    log: { start: {}, operations }, strategy: { ...at(name).strategy, offer: offered() },
  }) as unknown as BoardAnswer;
  board.answer = answer(step, []);
  const sent: { say?: string; set: Change[] }[] = [];
  let next = step;
  vi.spyOn(app.client, 'storyboardEdit').mockImplementation(async (_t, _p, ops) => {
    sent.push(...ops as never[]);
    return { operations: ops.map(o => ({ schema: 'rushes.edit_log/1', by: 'person', at: '2026-01-01T10:00:00Z', ...o })) as never, total: ops.length };
  });
  vi.spyOn(app.client, 'storyboard').mockImplementation(async () => answer(next, board.operations.slice()));
  const make = vi.spyOn(app.client, 'storyboardMake').mockResolvedValue({ making: null });
  board.open();
  s.board = board;
  return { s, board, sent, make, then: (name: string) => (next = name) };
}

it('asks one thing at a time at hands-on, and sends an answer as one edit', async () => {
  const { sent, then } = talk();
  autonomy.set('hands-on');
  expect(await screen.findByText('What should somebody remember from this video?')).toBeVisible();
  expect(screen.getAllByTestId('agent-question')).toHaveLength(1);
  then('point handed back');
  await fireEvent.click(screen.getByRole('button', { name: 'You decide' }));
  expect(await screen.findByText('Who tied the boat to the wall?')).toBeVisible();
  const own = sent.filter(o => o.say);
  expect(own).toHaveLength(1);
  expect(own[0].set.at(-1)).toMatchObject({ entry: 'strategy/point', to: { by: 'rushes' } });
});

it('takes the answer in own words, and makes the storyboard again when it says what the video is about', async () => {
  const { sent, make, then } = talk();
  await fireEvent.click(await screen.findByText('Write an answer'));
  expect(screen.getByText('Answering: Who tied the boat to the wall?')).toBeVisible();
  then('answered in own words');
  await send('My grandfather.');
  await waitFor(() => expect(make).toHaveBeenCalledOnce());
  // the same edit the server's own examples make, and no version is pinned by it
  const entries = Object.fromEntries(sent.flatMap(o => o.set).map(c => [c.entry, 'to' in c && c.to]));
  expect(entries).toEqual(talked.cases.find(c => c.name === 'answered in own words')!.entries);
  await waitFor(() => expect(screen.queryByTestId('agent-question')).toBeNull());
});

it('asks nothing at hands-off, says what was decided and why, and gives any of it back', async () => {
  talk();
  autonomy.set('hands-off');
  await fireEvent.click(await screen.findByText('7 things decided about the video'));
  expect(screen.queryByTestId('agent-question')).toBeNull();
  expect(screen.getByText('It says what the video holds.')).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Let me decide this: Title' }));
  expect(await screen.findByText('What should it be called?')).toBeVisible();
  await fireEvent.click(screen.getByText('Not now'));
  await waitFor(() => expect(screen.queryByTestId('agent-question')).toBeNull());
});

it('hands over the rest in one edit, and changing the level keeps every answer', async () => {
  const { sent, then } = talk('title');
  autonomy.set('hands-on');
  await screen.findByText('How should it open?');
  autonomy.set('guided');
  await waitFor(() => expect(screen.queryByTestId('agent-question')).toBeNull());
  autonomy.set('hands-on');
  await screen.findByText('How should it open?');
  then('the rest');
  await fireEvent.click(screen.getByText('Decide the rest for me'));
  await waitFor(() => expect(screen.queryByTestId('agent-question')).toBeNull());
  expect(sent.filter(o => o.say)).toHaveLength(1);
  await fireEvent.click(screen.getByText('7 things decided about the video'));
  expect(screen.getByText('One dry night')).toBeVisible();
});

it('shows sign-off and current work separately and omits the heading beneath the tab', async () => {
  const s = new Session('take', 'profile');
  s.agent.uncertain = [captions];
  s.run.order = ['audio', 'matte'];
  s.run.stages = { audio: { name: 'audio', status: 'running' }, matte: { name: 'matte', status: 'waiting' } } as never;
  const { rerender } = render(AgentPanel, { s, tabbed: true, summary: { kind: 'running' } as RunSummary });
  expect(screen.queryByRole('heading', { name: 'Agent' })).toBeNull();
  expect(screen.getByTestId('agent-now')).toHaveTextContent('Mixing the sound');
  expect(screen.getByText('Next, separating you from the background.')).toBeVisible();
  await rerender({ s, summary: { kind: 'needs-you', needsYou: { group: 'look' } } as RunSummary });
  expect(screen.getByTestId('agent-now')).toHaveTextContent('Waiting for you');
  expect(screen.queryByTestId('agent-question')).toBeNull();
});

it('offers one keyboard-accessible menu for frequency and co-pilot', async () => {
  app.caps.copilot = true;
  vi.spyOn(app.client, 'copilotAvailable').mockResolvedValue({ copilot: true });
  open();
  const trigger = screen.getByRole('button', { name: /^How often to ask/ });
  expect(screen.queryByRole('combobox')).toBeNull();
  await fireEvent.click(trigger);
  expect(screen.getAllByRole('radio')).toHaveLength(3);
  expect(screen.getByRole('radio', { name: 'Guided' })).toBeChecked();
  expect(screen.getByRole('combobox', { name: 'Co-pilot' })).toBeVisible();
  await fireEvent.keyDown(window, { key: 'Escape' });
  expect(trigger).toHaveFocus();
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
});

it('prioritizes a selected Review item over an open question and allows clearing it', async () => {
  const { s } = open();
  s.agent.uncertain = [captions];
  await fireEvent.click(await screen.findByText('Write another answer'));
  expect(screen.getByText('Answering: Captions')).toBeVisible();
  s.point = { id: zoom.decision, at: 21, label: 'Camera' };
  expect(await screen.findByText('About Camera, 0:21')).toBeVisible();
  expect(screen.queryByText('Answering: Captions')).toBeNull();
  await send('Key lines only');
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ id: zoom.decision, text: 'Key lines only' })));
  expect(screen.getByText('Which lines should have captions?')).toBeVisible();
});

it('keeps explicit reply mode until cancelled and sends a free reply as a change', async () => {
  const { s } = open();
  s.agent.uncertain = [captions];
  await fireEvent.click(await screen.findByText('Write another answer'));
  s.agent.decisions = [zoom];
  await fireEvent.click(await screen.findByLabelText('Cancel reply'));
  expect(screen.queryByText('Answering: Captions')).toBeNull();
  await fireEvent.click(screen.getByText('Write another answer'));
  await send('Only the introduction?');
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({
    mode: 'change', words: 'Only the introduction?', text: 'Captions: only the introduction?, instead of every sentence',
  })));
});

it('plays and requests a scripted take by line number without sending the score', async () => {
  app.caps.source_media = true;
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  const { s } = open();
  s.agent.considering = { id: 'c', question: 'Script line 3', stage: 'retakes', criteria: [], t: 1, candidates: [
    { id: 'a', label: 'Take 1', score: 0.4, source: 'take.mp4', start: 3, duration: 2 },
    { id: 'b', label: 'Take 2', recommended: true },
  ] };
  await fireEvent.click(await screen.findByRole('button', { name: /Play Take 1/ }));
  expect(play).toHaveBeenCalledOnce();
  expect((screen.getByLabelText('Take 1') as HTMLVideoElement).currentTime).toBe(3);
  expect(screen.getByLabelText('Take 1')).toHaveAttribute('src', expect.stringContaining('source/take.mp4'));
  expect(screen.getByText('Recommended')).toBeVisible();
  expect(screen.getByText(/score: 0.4$/)).not.toBeVisible();
  await send('Use take 1');
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({
    text: 'Script line 3: use take 1', words: 'Use take 1', mode: 'change',
  })));
});

it('keeps planning records and empty choices out of the conversation', async () => {
  const { s } = open();
  s.run.unneeded = { captions: 'No words found' };
  s.agent.uncertain = [captions];
  s.agent.decisions = ['chapter titles: tier rules', 'topic line: tier none', 'Nothing to change'].map((choice, i) => ({
    id: String(i), choice, why: i ? 'No text' : 'plan.llm = false', rejected: [], confidence: 0.3,
    decision: null, stage: 'plan', t: 1,
  }));
  await waitFor(() => expect(screen.getByRole('textbox')).toBeVisible());
  expect(screen.queryByTestId('agent-decision')).toBeNull();
  expect(screen.queryByTestId('agent-question')).toBeNull();
  expect(s.agent.decisions).toHaveLength(3);
});

const offer = { what: 'sound', times: 3, keys: ['sound.music'], own: true, name: 'mine' };
function withOffer(o: Partial<typeof offer> = {}) {
  let now: typeof offer | null = { ...offer, ...o };
  const t = talk('nothing decided', () => now);
  const learn = vi.spyOn(app.client, 'profileLearnAnswer').mockImplementation(async () => (now = null, { rows: [], blocked_by_lock: [], rejected: [], takes: [], profile: o.name ?? 'mine', written: ['sound.music'], undo: 4 }));
  return { ...t, learn };
}

it('offers the same answer once, puts it in the profile, and takes it back', async () => {
  const { learn, sent, s } = withOffer();
  expect(await screen.findByText(/the same answer in your last 3 videos/)).toBeVisible();
  expect(screen.getAllByTestId('agent-question')).toHaveLength(1);
  await fireEvent.click(screen.getByRole('button', { name: 'Put it in my taste' }));
  expect(await screen.findByTestId('agent-kept')).toHaveTextContent('is now part of mine, so I stop asking');
  expect(learn).toHaveBeenCalledWith(s.profile, { accept: ['sound.music'] });
  expect(await screen.findByText('Who tied the boat to the wall?')).toBeVisible();
  expect(sent.filter(o => o.say)).toHaveLength(0); // this video is not changed by it
  const back = vi.spyOn(app.client, 'restoreProfile').mockResolvedValue({} as never);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled());
  await fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
  await waitFor(() => expect(screen.getByTestId('agent-kept')).toHaveTextContent('Taken back.'));
  expect(back).toHaveBeenCalledWith('mine', 4);
  expect(learn).toHaveBeenLastCalledWith(s.profile, { reject: ['sound.music'] });
});

it('remembers a no, and makes a new profile where the one in use is not the person’s own', async () => {
  const first = withOffer();
  await fireEvent.click(await screen.findByRole('button', { name: 'No, keep asking' }));
  expect(await screen.findByText('Who tied the boat to the wall?')).toBeVisible();
  expect(first.learn).toHaveBeenCalledWith(first.s.profile, { reject: ['sound.music'] });
  expect(screen.queryByTestId('agent-kept')).toBeNull();
  cleanup();
  const { learn, s } = withOffer({ own: false, name: 'my-talking-head' });
  await fireEvent.click(await screen.findByRole('button', { name: 'Put it in my taste' }));
  expect(await screen.findByTestId('agent-kept')).toHaveTextContent('Choose it for your next video.');
  expect(learn).toHaveBeenLastCalledWith(s.profile, { accept: ['sound.music'], name: 'my-talking-head' });
});

it('offers nothing at hands-off', async () => {
  autonomy.set('hands-off');
  withOffer();
  expect(await screen.findByText(/things decided about the video/)).toBeVisible();
  expect(screen.queryByTestId('agent-question')).toBeNull();
});

it('says when a profile asks less than its person usually wants', async () => {
  autonomy.set('hands-on');
  const { s } = talk();
  autonomy.profile = s.profile;
  autonomy.know([{ name: s.profile, level: 'hands-off' }]);
  try {
    expect(await screen.findByTestId('agent-level')).toHaveTextContent('This taste starts hands-off. You usually work hands-on.');
    expect(screen.queryByTestId('agent-question')).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: 'Work hands-on' }));
    expect(await screen.findByText('What should somebody remember from this video?')).toBeVisible();
    expect(screen.queryByTestId('agent-level')).toBeNull();
  } finally { autonomy.know([]); autonomy.profile = ''; }
});

it('says what it understood before it asks to spend minutes on it', async () => {
  const { s } = open();
  s.lastSecs = { render: 290 };
  vi.spyOn(app.client, 'parseDirection').mockResolvedValue({ understood: true, via: 'rules', message: '', changes: [{ decision: { id: 'cut:aaaaaaa', rev: '1', action: 'reject' }, say: 'Remove piece 2', stage: 'cut', t: 8 }] });
  vi.spyOn(app.client, 'reviewPack').mockResolvedValue({ cuts: [{ id: 'cut:aaaaaaa', src0: 0, src1: 4, out0: 8, out1: 12 }], removed: [] } as never);
  await send('Remove this');
  expect(await screen.findByTestId('understood')).toHaveTextContent('At 0:08: remove piece 2. The video gets about 4.0 s shorter.');
  expect(screen.getByText(/about 5 min\. Make this change\?/)).toBeVisible();
  await fireEvent.click(screen.getByText('Cancel'));
  vi.mocked(app.client.parseDirection).mockResolvedValue({ understood: false, via: null, message: '', changes: [] });
  await send('Make it feel warmer');
  expect(await screen.findByTestId('understood')).toHaveTextContent('I could not tell yet what to change.');
  expect(app.client.say).not.toHaveBeenCalled();
});

it('estimates a change that names a taste without the name, and sends it with it', async () => {
  const { s } = open();
  s.lastSecs = { render: 90 };
  const text = 'Cut the first sentence in #plain-spoken';
  vi.spyOn(app.client, 'profiles').mockResolvedValue([{ name: 'plain-spoken', description: '' }]);
  const parse = vi.spyOn(app.client, 'parseDirection').mockResolvedValue({ understood: true, via: 'rules', message: '', changes: [{ say: 'Cut the first sentence', stage: 'cut', t: null }] });
  vi.spyOn(app.client, 'reviewPack').mockResolvedValue({ cuts: [], removed: [] } as never);
  await fireEvent.input(screen.getByLabelText('Message to Rushes'), { target: { value: text } });
  await fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  expect(await screen.findByTestId('understood')).toHaveTextContent(/^Cut the first sentence\.$/);
  expect(parse.mock.calls[0][2]).toMatchObject({ text: 'Cut the first sentence' });
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByText('Make change'));
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ text })));
});

it('says each notice in plain words with its time, once, and leaves the rest to the log', async () => {
  const { s } = open();
  const note = (stage: string, message: string, t: number, video_t?: number) => ({ stage, kind: 'warning', message, fix: null, t, ...(video_t === undefined ? {} : { video_t }) });
  const unused = (engine: string) => `remote worker not used for ${engine} (the worker does not offer ${engine}); running it on cpu instead, which can be far slower`;
  s.run = { ...s.run, notices: [
    note('matte', unused('matte/birefnet'), 1),
    note('skin', unused('skin/mediapipe'), 2),
    note('scenes', 'One drawn scene was left out.', 3, 12),
    note('scenes', 'One drawn scene was left out.', 4, 75),
    note('graphics', 'graphics: a wording nobody wrote a sentence for', 5),
    note('qa', 'Cinetic: motion graphics: HyperFrames (card-1: no Cinetic result)', 6),
  ] };
  await waitFor(() => expect(screen.getAllByTestId('agent-notes')).toHaveLength(3));
  const said = screen.getAllByTestId('agent-notes').map((el) => el.querySelector('p')!.textContent);
  expect(new Set(said).size).toBe(3);
  expect(said.join(' ')).not.toMatch(/worth checking|wording nobody/);
  expect(screen.getByText(/left out a drawn scene/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Watch 0:12' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Watch 1:15' })).toBeVisible();
  expect(screen.getByText(/Person cut-out, Skin/)).toBeVisible();
});

it('does not repeat what the final check lists', async () => {
  const { s, panel } = open();
  s.run = { ...s.run, notices: [{ stage: 'qa', kind: 'warning', message: 'Cinetic: motion graphics: HyperFrames (card-1: no Cinetic result)', fix: null, t: 1 }] };
  expect(await screen.findByText(/the best tool for the graphics/)).toBeVisible();
  await panel.rerender({ s, summary: { kind: 'failed', failure: { gates: [{ name: 'first_choice', plain: 'first choice', kind: 'failed' }], checks: [{ id: 'first_choice', sentence: 'The first choice for motion graphics (Cinetic) did not deliver its result.' }] } } as unknown as RunSummary });
  await waitFor(() => expect(screen.queryByTestId('agent-notes')).toBeNull());
});

it('says two decisions that read the same once, with both inside', async () => {
  const { s } = open();
  const d = (id: string, t: number, confidence: number) => ({ id, decision: `cut:${id}`, choice: `word trim: ${id}`, why: 'a stumble', rejected: [], confidence, stage: 'cut', t });
  s.agent = { ...s.agent, decisions: [d('a', 1, 0.9), d('b', 2, 0.9)] };
  const line = await screen.findByRole('button', { name: /I cut a few words \(2 times\)/ });
  expect(screen.queryAllByTestId('agent-decision')).toHaveLength(0);
  await fireEvent.click(line);
  expect(screen.getAllByTestId('agent-decision')).toHaveLength(2);
  expect(screen.queryByRole('button', { name: 'Reject all' })).toBeNull();
});
