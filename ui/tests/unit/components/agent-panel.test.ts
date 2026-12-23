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
  await fireEvent.click(screen.getByRole('button', { name: 'Go ahead' }));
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
  expect(await screen.findByText(/I chose “Short”/)).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: /^How often to ask/ }));
  await fireEvent.click(screen.getByRole('radio', { name: 'Hands-on' }));
  expect(screen.getAllByRole('textbox')).toHaveLength(1);
  expect(screen.getByPlaceholderText('Type your answer')).toBe(screen.getByLabelText('Message to Rushes'));
  await send('Longer');
  await waitFor(() => expect(s.changes[0]?.label).toContain('Longer'));
  expect(screen.getByText(/You answered “Longer”/)).toBeVisible();
  expect(screen.queryByPlaceholderText('Type your answer')).toBeNull();
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByRole('radio', { name: 'Hands-off' }));
  expect(screen.queryByRole('button', { name: 'Something else…' })).toBeNull();
});

it('says each decision in one message and asks about the unsure one inside its own message', async () => {
  const { s } = open();
  s.agent.decisions = [
    { id: 'b', choice: 'Push in to 108% at 0:21', why: 'tightens a long pause', rejected: [{ label: 'No push-in' }], confidence: 0.62, decision: 'move:7a2f10c3d4', stage: 'moves', t: 2, video_t: 21 },
    { id: 'a', choice: 'Keep the second attempt', why: 'the first one breaks off', rejected: [], confidence: 0.95, decision: null, stage: 'retakes', t: 1, video_t: 7 },
  ];
  expect(await screen.findByText('I kept the second take because the first take ended early.')).toBeVisible();
  expect(screen.getByText('Does the slight zoom at 0:21 help?')).toBeVisible();
  expect(screen.queryByText(/%/)).toBeNull();
  expect(screen.queryByText(/Worth a look/)).toBeNull();
  expect(screen.getByRole('button', { name: /Preview at 0:21/ })).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Remove zoom' }));
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ text: 'Remove this', id: 'move:7a2f10c3d4', mode: 'change' })));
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

it('keeps the open question last even with queued messages and advances through feedback and unsure choices', async () => {
  const { s } = open();
  s.active = { state: 'running' } as never;
  s.agent.decisions = [zoom];
  s.agent.uncertain = [captions, { ...captions, id: 'length', question: 'Which length?', options: ['Short', 'Long'], default: 'Short', stage: 'cut' }];
  const field = screen.getByLabelText('Message to Rushes');
  const log = screen.getByRole('log');
  expect(await screen.findByText('Answering: Captions')).toBeVisible();
  expect(screen.getByText('2 more questions after this')).toBeVisible();
  expect(screen.getAllByTestId('agent-question')).toHaveLength(1);
  expect(log).not.toHaveTextContent('Waiting for you');
  expect(log).toHaveTextContent('I used captions on every sentence.');
  expect(screen.queryByText('Keep zoom')).toBeNull();
  expect(screen.queryByText('Bigger captions')).toBeNull();
  await send('Could you change this?');
  expect(await screen.findByText(/when the run ends/)).toBeVisible();
  expect(log.lastElementChild).toBe(screen.getByTestId('agent-question'));
  expect(s.changes).toHaveLength(0);
  expect(screen.getByRole('button', { name: 'Answer' })).toBeDisabled();
  await send('Key lines only');
  expect(s.fb.dirty).toBe(true);
  expect(screen.getByText(/You answered “Key lines only”/)).toBeVisible();
  const file = s.feedbackFile();
  vi.spyOn(app.client, 'saveFeedback').mockResolvedValue(undefined as never);
  await fireEvent.click(screen.getByRole('button', { name: 'Save feedback' }));
  expect(s.fb.dirty).toBe(false);
  expect(screen.getByText('Feedback saved.')).toBeVisible();
  const reload = new Session('take', 'profile');
  vi.spyOn(app.client, 'feedback').mockResolvedValue(file);
  await reload.loadFeedback();
  expect(reload.changes).toMatchObject([{ answer: true, id: 'style', label: 'answer: Key lines only' }]);
  expect(screen.getByText('1 more question after this')).toBeVisible();
  await fireEvent.click(screen.getByText('Keep it'));
  expect(field).toHaveAttribute('placeholder', 'Type your answer');
  expect(screen.getByText('Answering: Zoom')).toBeVisible();
  await fireEvent.click(screen.getByLabelText('Stop answering: Zoom'));
  expect(field).toHaveFocus();
  expect(field).toHaveAttribute('placeholder', 'Ask about the edit or request a change.');
  expect(screen.queryByText('Bigger captions')).toBeNull();
  s.active = null;
  await waitFor(() => expect(app.client.say).toHaveBeenCalledWith('take', expect.objectContaining({ mode: 'ask', text: 'Could you change this?' })));
});

it('suggestions fill and focus the box, never overwrite a draft or send, and hide for a point and a queued turn', async () => {
  const { s } = open();
  const field = screen.getByLabelText('Message to Rushes');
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
  await screen.findByText('Bigger captions');
  s.point = { at: 7 };
  await screen.findByText('About 0:07');
  expect(screen.queryByText('Bigger captions')).toBeNull();
  s.active = { state: 'running' } as never;
  await send('Shorten this');
  expect(screen.queryByText('Bigger captions')).toBeNull();
});

it('stores a stable keep as a Review vote and undoes only that vote, with session-only fallback', async () => {
  const { s } = open();
  s.agent.decisions = [zoom];
  await fireEvent.click(await screen.findByText('Keep zoom'));
  expect(s.feedbackFile().decisions).toEqual([{ id: zoom.decision, action: 'approve' }]);
  expect(screen.getByText('Zoom kept.')).toBeVisible();
  expect(screen.getByText('Save feedback')).toBeVisible();
  s.edit((fb, changes) => ({ fb, changes: [...changes, { id: 'other', label: 'Another change' }] }));
  await fireEvent.click(screen.getByText('Undo'));
  expect(s.feedbackFile().decisions).toEqual([]);
  expect(s.changes).toHaveLength(1);
  s.agent.decisions = [{ ...zoom, decision: null }];
  await fireEvent.click(await screen.findByText('Keep zoom'));
  expect(screen.getByText('Zoom kept for this session.')).toBeVisible();
  expect(s.feedbackFile().decisions).toEqual([]);
  await fireEvent.click(screen.getByText('Undo'));
  expect(screen.getByText('Remove zoom')).toBeVisible();
});

it('cancels a queued removal and uses the server undo for a delivered change', async () => {
  const { s } = open();
  s.active = { state: 'running' } as never;
  s.agent.decisions = [zoom];
  await fireEvent.click(await screen.findByText('Remove zoom'));
  expect(screen.getByText(/when this run ends/)).toBeVisible();
  expect(screen.queryByText('Keep zoom')).toBeNull();
  await fireEvent.click(screen.getByText('Undo'));
  expect(screen.getByText('Keep zoom')).toBeVisible();
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByText('Remove zoom'));
  s.active = null;
  await waitFor(() => expect(saved).toHaveLength(2));
  await fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
  await waitFor(() => expect(app.client.say).toHaveBeenLastCalledWith('take', expect.objectContaining({ mode: 'undo', undo: 'm2' })));
  expect(await screen.findByText('Keep zoom')).toBeVisible();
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
  await send('Yes');
  expect(s.fb.votes[zoom.decision].action).toBe('approve');
});

it('shows one storyboard question, handles its typed answer, and shows only choices at hands-off', async () => {
  const { s } = open();
  const board = new BoardSession(app.client, s.take, s.profile);
  board.answer = { ...examples, state: 'ready', rev: 'abc', log: { start: {}, operations: [] } } as unknown as BoardAnswer;
  s.board = board;
  autonomy.level = 'hands-on';
  expect(await screen.findByText('Answering: Opening')).toBeVisible();
  expect(screen.getAllByTestId('agent-question')).toHaveLength(1);
  await send('Open on the garden');
  expect(screen.getByText('Answering: Title')).toBeVisible();
  autonomy.level = 'hands-off';
  await waitFor(() => expect(screen.queryByTestId('agent-question')).toBeNull());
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

it('proposes a Review removal by id and revision, and seeking the video keeps the answer chip', async () => {
  const { s } = open();
  const seek = vi.fn();
  s.review = { list: [{ id: zoom.decision, rev: 'rev1' } as never], seek, saving: false, src: '', off: 0 };
  s.agent.decisions = [zoom];
  await fireEvent.click(await screen.findByText('Preview at 0:21'));
  expect(seek).toHaveBeenCalledWith(21);
  expect(screen.getByText('Answering: Zoom')).toBeVisible();
  await fireEvent.click(screen.getByText('Remove zoom'));
  expect(s.feedbackFile().decisions).toEqual([{ id: zoom.decision, rev: 'rev1', action: 'reject' }]);
  expect(screen.getByText(/Choose Apply in Review/)).toBeVisible();
  await fireEvent.click(screen.getByText('Undo'));
  expect(s.fb.dirty).toBe(false);
  expect(app.client.say).not.toHaveBeenCalled();
});

it('keeps an answer attached through new events and remembers an explicit dismissal', async () => {
  const { s } = open();
  s.agent.uncertain = [captions];
  const field = screen.getByLabelText('Message to Rushes');
  await screen.findByText('Answering: Captions');
  await fireEvent.input(field, { target: { value: 'Key lines only' } });
  s.agent = { ...s.agent, decisions: [zoom] };
  await screen.findByText('1 more question after this');
  await fireEvent.click(screen.getByLabelText('Stop answering: Captions'));
  s.agent = { ...s.agent, decisions: [] };
  await waitFor(() => expect(screen.queryByText('1 more question after this')).toBeNull());
  expect(field).toHaveValue('Key lines only');
  expect(screen.queryByText('Answering: Captions')).toBeNull();
});

it('offers to add skipped music rather than remove it and records the request as feedback', async () => {
  const { s } = open();
  s.agent.decisions = [{ ...zoom, decision: null, stage: 'audio', choice: 'music under the opening: none' }];
  await fireEvent.click(await screen.findByText('Add music'));
  expect(s.changes[0].label).toBe('answer: Add music at 0:21');
  expect(app.client.say).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByText('Undo'));
  expect(screen.getByText('Keep as is')).toBeVisible();
});

it('keeps newer messages below answered questions', async () => {
  const { s } = open();
  s.agent.uncertain = [captions];
  await fireEvent.click(await screen.findByText('Key lines only'));
  vi.setSystemTime(Date.now() + 1000);
  try {
    vi.mocked(app.client.say).mockResolvedValueOnce({
      message: { id: 'm1', from: 'you', text: 'What next?', at: new Date().toISOString() },
      reply: { id: 'm2', from: 'rushes', text: 'A quieter opening.', at: new Date().toISOString() },
      run: null, next: null, rerun_from: null,
    });
    await send('What next?');
    await screen.findByText('A quieter opening.');
    expect(screen.getByRole('log').lastElementChild).toHaveTextContent('A quieter opening.');
  } finally { vi.useRealTimers(); }
});
