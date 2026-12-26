import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import { afterEach, expect, it, vi } from 'vitest';
import RunLine from '../../../src/components/RunLine.svelte';
import type { Act, Line } from '../../../src/lib/runLine';

import TakeShell from '../../../src/views/TakeShell.svelte';
import { Session } from '../../../src/lib/session.svelte';
import { TakeRuns } from '../../../src/lib/takeRuns.svelte';
import { tasks } from '../../../src/lib/tasks.svelte';
import { app } from '../../../src/lib/app.svelte';
import { reduceAll } from '../../../src/lib/runModel';

afterEach(cleanup);
const line = (more: Partial<Line> = {}): Line => ({ id: 'running', tone: 'going', text: 'Rendering the video', more: 'about 1 min left', acts: [{ id: 'pause', label: 'Pause' }], bar: 0.4, ...more });

it('keeps the keyboard on the button that changes its word, and never lets it fall off the line', async () => {
  const onact = vi.fn();
  const { rerender } = render(RunLine, { line: line(), onact });
  const button = screen.getByRole('button', { name: 'Pause' });
  button.focus();
  await rerender({ line: line({ id: 'paused', acts: [{ id: 'resume', label: 'Resume', main: true }, { id: 'cancel', label: 'Cancel' }] }), onact });
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Resume' }));
  await rerender({ line: line({ id: 'waiting', acts: [{ id: 'sign', label: 'Looks right, continue', main: true }] }), onact });
  await tick(); await tick();
  expect(document.activeElement).toHaveClass('run-line'); // not on the new button: a second press must not sign anything
});
it('does nothing while it is busy, and says so without losing the focus', async () => {
  const onact = vi.fn();
  render(RunLine, { line: line(), busy: true, onact });
  const button = screen.getByRole('button', { name: 'Pause' });
  expect(button).toHaveAttribute('aria-disabled', 'true');
  expect(button).not.toBeDisabled();
  await fireEvent.click(button);
  expect(onact).not.toHaveBeenCalled();
});
it('has one white button at most, none when the page has a more important one, and tells how saving stands', async () => {
  const acts: Act[] = [{ id: 'sign', label: 'Looks right, continue', main: true }, { id: 'change', label: 'Change something' }];
  const { container, rerender } = render(RunLine, { line: line({ acts }), save: 'saved', onact: vi.fn() });
  expect(container.querySelectorAll('.primary')).toHaveLength(1);
  expect(screen.getByTestId('save-state')).toHaveTextContent('Saved');
  await rerender({ line: line({ acts }), save: 'failed', plain: true, onact: vi.fn() });
  expect(container.querySelectorAll('.primary')).toHaveLength(0);
  expect(screen.getByTestId('save-state')).toHaveTextContent('Not saved. Trying again…');
  await rerender({ line: line({ acts }), save: 'waiting', onact: vi.fn() });
  expect(screen.getByTestId('save-state')).toHaveTextContent('');
});

function project() {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  vi.spyOn(app.client, 'profiles').mockResolvedValue([]);
  vi.spyOn(app.client, 'get').mockResolvedValue({ files: [] });
  vi.spyOn(app.client, 'qa').mockResolvedValue({});
  vi.spyOn(app.client, 'runs').mockResolvedValue([]);
  vi.spyOn(app.client, 'takes').mockResolvedValue([]);
  const opened = vi.spyOn(Session.prototype, 'open').mockImplementation(() => {});
  const listed = vi.spyOn(TakeRuns.prototype, 'open').mockImplementation(() => {});
  app.route = { view: 'outputs', take: 'clip', profile: 'talk' };
  app.caps.signoff = true;
  render(TakeShell, { take: 'clip', profile: 'talk' });
  const s = opened.mock.instances[0] as Session;
  s.heard = s.runKnown = true;
  return { s, runs: listed.mock.instances[0] as TakeRuns };
}
const initialCaps = { ...app.caps };
afterEach(() => { app.caps = { ...initialCaps }; app.lost = false; vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('continues a held run with sign-offs even in another browser', async () => {
  const { s } = project();
  const run = vi.spyOn(app.client, 'run').mockResolvedValue({} as never);
  vi.spyOn(app.client, 'sign').mockResolvedValue({ groups: [] } as never);
  s.run = reduceAll([{ type: 'run_start', run: 'r', stages: ['render'], t: 1 },
    { type: 'run_end', run: 'r', t: 2, ok: false, waits_for: 'signoff', group: 'cut' }] as never);
  await tick();
  await fireEvent.click(screen.getByRole('button', { name: /Looks right/ }));
  await vi.waitFor(() => expect(run).toHaveBeenCalled());
  expect(run.mock.calls[0][1]).toMatchObject({ signoff: true });
});

it('disables the run controls in More when the server goes away', async () => {
  const { s } = project();
  s.active = { state: 'running', run_id: 'a', take: 'clip', profile: 'talk' };
  app.lost = 'away';
  await fireEvent.click(screen.getByRole('button', { name: /^More:/ }));
  for (const name of ['Pause run', 'Cancel run']) expect(screen.getByRole('menuitem', { name: new RegExp(name) })).toBeDisabled();
});

it('waits for the list, then shows a paused run and subtracts the pause from the clock', async () => {
  const { s, runs } = project();
  await fireEvent.click(screen.getByRole('button', { name: /Choose another run/ }));
  expect.soft(screen.getByRole('listbox')).not.toHaveTextContent('No runs yet');
  runs.loaded = true;
  runs.rows = [{ profile: 'talk', running: 'r', status: 'partial', draft: false, master: false, outdir: '' }];
  s.active = { take: 'clip', profile: 'talk', run_id: 'r', state: 'paused', started: tasks.now - 100, pauses: [[tasks.now - 80, tasks.now - 20]] };
  await tick();
  expect.soft(screen.getByRole('option')).toHaveTextContent('Paused');
  s.active!.state = 'running';
  await tick();
  expect(document.querySelector('.run-line')).toHaveTextContent('0:40');
});

it('shows the storyboard here and approves only the version shown', async () => {
  const { s } = project();
  app.caps.storyboard_approval = true;
  const { board, words } = (await import('../../../../tests/data/storyboard-edits.json')).default;
  const run = vi.spyOn(app.client, 'run').mockResolvedValue({} as never);
  const approve = vi.spyOn(app.client, 'storyboardApprove').mockResolvedValue({ approved: true });
  vi.spyOn(app.client, 'storyboard').mockResolvedValue({ state: 'ready', board, words, log: { start: {}, operations: [] }, approval: { state: 'none', seen: 'v1' } } as never);
  s.run = reduceAll([{ type: 'run_start', run: 'r', stages: ['cut'], t: 1 },
    { type: 'run_end', run: 'r', t: 2, ok: false, waits_for: 'storyboard', message: 'Waiting' }] as never);
  await tick();
  const button = document.querySelector<HTMLElement>('[data-act="approve"]');
  expect(button).toBeTruthy();
  await fireEvent.click(button!);
  expect(screen.getByRole('alertdialog')).toHaveTextContent(board.title);
  expect(approve).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByRole('button', { name: 'Approve and build' }));
  expect(approve).toHaveBeenCalledWith('clip', 'talk', 'v1');
  await vi.waitFor(() => expect(run).toHaveBeenCalledOnce());
  expect(app.route.view).toBe('outputs');
});

it('does not sign or start when the server cannot keep sign-offs', async () => {
  const { s } = project();
  app.caps.signoff = false;
  const run = vi.spyOn(app.client, 'run');
  const sign = vi.spyOn(app.client, 'sign').mockResolvedValue({ groups: [] } as never);
  const notice = vi.spyOn(app, 'toast').mockImplementation(() => {});
  s.run = reduceAll([{ type: 'run_start', run: 'r', stages: ['render'], t: 1 },
    { type: 'run_end', run: 'r', t: 2, ok: false, waits_for: 'signoff', group: 'look' }] as never);
  await tick();
  await fireEvent.click(screen.getByRole('button', { name: /Looks right/ }));
  expect(sign).not.toHaveBeenCalled();
  expect(run).not.toHaveBeenCalled();
  expect(notice).toHaveBeenCalledOnce();
});
