import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import examples from '../../../../tests/data/storyboard-edits.json';
import { ApiError } from '../../../src/lib/api';
import { app } from '../../../src/lib/app.svelte';
import { autonomy } from '../../../src/lib/autonomy.svelte';
import { commands } from '../../../src/lib/commands.svelte';
import { Session } from '../../../src/lib/session.svelte';
import { shell } from '../../../src/lib/shell.svelte';
import type { BoardAnswer } from '../../../src/lib/storyboard';
import { TakeRuns } from '../../../src/lib/takeRuns.svelte';
import StoryboardView from '../../../src/views/StoryboardView.svelte';
import TakeShell from '../../../src/views/TakeShell.svelte';

vi.mock('../../../src/lib/boardPlayer', () => ({
  createBoardPlayer: () => ({ on() {}, load() {}, destroy() {} }),
}));
const original = app.caps, phone = shell.phone, profile = autonomy.profile;
afterEach(() => { cleanup(); app.caps = original; shell.phone = phone; autonomy.profile = profile; vi.restoreAllMocks(); });

async function open() {
  app.caps = { ...original, storyboard_approval: true };
  shell.phone = true;
  const board = {
    state: 'ready', rev: 'aaaaaaaa', newest: 'aaaaaaaa', stamp: 'first', making: null,
    board: examples.board, words: examples.words, captions: examples.captions, files: {},
    log: { start: {}, operations: [] },
    approval: { state: 'none', seen: '11111111', by: null, at: null, changes: [] },
  } as unknown as BoardAnswer;
  let current = board;
  const show = (answer: BoardAnswer) => { current = answer; };
  const read = vi.spyOn(app.client, 'storyboard').mockImplementation(async () => current);
  const approve = vi.spyOn(app.client, 'storyboardApprove').mockImplementation(async (_take, _profile, seen) => {
    const approved = seen !== null;
    show({ ...current, approval: { ...current.approval!, state: approved ? 'approved' : 'none', by: approved ? 'person' : null } });
    return { approved };
  });
  const error = vi.spyOn(app, 'error').mockImplementation(() => {});
  const onbuild = vi.fn(async () => {});
  const s = new Session('take', 'profile');
  render(StoryboardView, { s, take: s.take, profile: s.profile, onbuild });
  const button = await screen.findByRole('button', { name: 'Approve and build' });
  return { b: s.board!, board, button, show, read, approve, error, onbuild };
}

it('does not build after the server refuses a storyboard edit', async () => {
  const { b, button, approve, onbuild } = await open();
  vi.spyOn(app.client, 'storyboardEdit').mockRejectedValue(new ApiError(400, null));
  b.edit('Change title', { title: 'A new title' });
  await b.sent;
  expect(b.refused).toBeTruthy();
  await fireEvent.click(button);
  expect(button).toBeDisabled();
  expect(commands.run('board.approve')).toBe(false);
  expect(screen.getByText(/Try it again or reload/)).toBeVisible();
  await expect(b.approve()).resolves.toBe(false);
  expect(approve).not.toHaveBeenCalled();
  expect(onbuild).not.toHaveBeenCalled();
});

it('stops the build if another edit is refused while approval is on its way', async () => {
  const { b, board, button, show, approve, onbuild } = await open();
  const request = vi.spyOn(b, 'approve');
  vi.spyOn(app.client, 'storyboardEdit').mockRejectedValue(new ApiError(400, null));
  approve.mockImplementation(async () => {
    b.edit('Change title', { title: 'A new title' });
    await b.sent;
    show({ ...board, approval: { ...board.approval!, state: 'approved' } });
    return { approved: true };
  });
  await fireEvent.click(button);
  await expect(request.mock.results[0].value).resolves.toBe(false);
  expect(b.refused).toBeTruthy();
  expect(onbuild).not.toHaveBeenCalled();
  expect(screen.getByText(/Try it again or reload/)).toBeVisible();
});

it('keeps the button and command off until the saved trim is on screen', async () => {
  const { b, board, show, button, approve, onbuild } = await open();
  vi.spyOn(app.client, 'storyboardEdit').mockImplementation(async () => {
    const operations = b.operations;
    show({ ...board, log: { start: {}, operations }, approval: { ...board.approval!, seen: '22222222' } });
    return { operations, total: operations.length };
  });
  b.shorten(examples.board.beats[0].id, 'start', 2.5, null);
  await waitFor(() => expect(button).toBeDisabled());
  expect(commands.run('board.approve')).toBe(false);
  b.settle();
  expect(commands.run('board.approve')).toBe(false);
  await b.sent;
  expect(approve).not.toHaveBeenCalled();
  expect(commands.run('board.approve')).toBe(true);
  await waitFor(() => expect(onbuild).toHaveBeenCalledOnce());
  expect(approve).toHaveBeenCalledWith('take', 'profile', '22222222');
});

it.each([{ approved: false }, {}, { approved: 'true' }, null])('does not build on an unconfirmed reply %j', async reply => {
  const { board, button, show, approve, error, onbuild } = await open();
  approve.mockImplementation(async () => {
    // An approval from another tab cannot confirm this request.
    show({ ...board, approval: { ...board.approval!, state: 'approved' } });
    return reply as { approved: boolean };
  });
  await fireEvent.click(button);
  await waitFor(() => expect(button).toBeEnabled());
  expect(approve).toHaveBeenCalledOnce();
  expect(onbuild).not.toHaveBeenCalled();
  expect(error).toHaveBeenCalledOnce();
});

it('keeps the server refusal and lets the person try again', async () => {
  const { button, approve, error, onbuild } = await open();
  const refusal = new ApiError(400, null);
  approve.mockRejectedValueOnce(refusal);
  await fireEvent.click(button);
  await waitFor(() => expect(button).toBeEnabled());
  expect(error).toHaveBeenCalledWith(refusal, 'Build did not start');
  expect(onbuild).not.toHaveBeenCalled();
  await fireEvent.click(button);
  await waitFor(() => expect(onbuild).toHaveBeenCalledOnce());
});

it('does not substitute a new approval version when the proposal and edits are unchanged', async () => {
  const { board, button, show, approve, onbuild, error } = await open();
  show({ ...board, approval: { ...board.approval!, seen: '22222222' } });
  await fireEvent.click(button);
  await waitFor(() => expect(button).toBeEnabled());
  expect(approve).not.toHaveBeenCalled();
  expect(onbuild).not.toHaveBeenCalled();
  expect(error).toHaveBeenCalledOnce();
  await fireEvent.click(button);
  await waitFor(() => expect(onbuild).toHaveBeenCalledOnce());
  expect(approve).toHaveBeenCalledWith('take', 'profile', '22222222');
});

it('does not approve from the old page when the check fails', async () => {
  const { button, read, approve, onbuild, error } = await open();
  read.mockRejectedValue(new Error());
  await fireEvent.click(button);
  await waitFor(() => expect(button).toBeEnabled());
  expect(approve).not.toHaveBeenCalled();
  expect(onbuild).not.toHaveBeenCalled();
  expect(error).toHaveBeenCalledOnce();
});

it.each(['none', 'changed'] as const)('stops if approval is now %s in another tab', async state => {
  const { board, show, button, approve, onbuild, error } = await open();
  approve.mockImplementation(async () => {
    show({ ...board, stamp: 'new', approval: { ...board.approval!, state } });
    return { approved: true };
  });
  await fireEvent.click(button);
  await waitFor(() => expect(button).toBeEnabled());
  expect(approve).toHaveBeenCalledOnce();
  expect(onbuild).not.toHaveBeenCalled();
  expect(error).toHaveBeenCalledOnce();
});

it('builds once after the server confirms the version on screen and allows withdrawal', async () => {
  const { button, approve, onbuild } = await open();
  await fireEvent.click(button);
  await waitFor(() => expect(onbuild).toHaveBeenCalledOnce());
  expect(approve).toHaveBeenCalledWith('take', 'profile', '11111111');
  await fireEvent.click(screen.getByRole('button', { name: 'Take it back' }));
  expect(await screen.findByRole('button', { name: 'Approve and build' })).toBeEnabled();
  expect(approve).toHaveBeenLastCalledWith('take', 'profile', null);
  expect(onbuild).toHaveBeenCalledOnce();
});

it('returns to the storyboard if a guided first run cannot check its approval', async () => {
  app.caps = { ...original, storyboard: true, storyboard_approval: true };
  vi.spyOn(Session.prototype, 'open').mockImplementation(function (this: Session) { this.conn = 'norun'; });
  vi.spyOn(Session.prototype, 'refreshStatus').mockResolvedValue();
  vi.spyOn(TakeRuns.prototype, 'open').mockImplementation(() => {});
  vi.spyOn(autonomy, 'ready').mockResolvedValue();
  vi.spyOn(app.client, 'storyboard').mockRejectedValue(new Error());
  const run = vi.spyOn(app.client, 'run').mockRejectedValue(new Error());
  const go = vi.spyOn(app, 'go').mockImplementation(() => {});
  render(TakeShell, { take: 'take', profile: 'profile' });
  expect(commands.run('run.start')).toBe(true);
  await waitFor(() => expect(go.mock.calls.length + run.mock.calls.length).toBe(1));
  expect(run).not.toHaveBeenCalled();
  expect(go).toHaveBeenCalledWith(expect.objectContaining({ view: 'storyboard' }));
});
