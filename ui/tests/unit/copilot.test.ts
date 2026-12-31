import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import CopilotChoice from '../../src/components/CopilotChoice.svelte';
import CopilotPanel from '../../src/components/CopilotPanel.svelte';
import { app } from '../../src/lib/app.svelte';
import { stageDevices, deviceSet } from '../../src/lib/stageDevices.svelte';
import type { FeedbackApplied } from '../../src/lib/types';

const project = { take: 'bread', profile: 'talking-head' };
afterEach(() => { cleanup(); vi.restoreAllMocks(); stageDevices.chosen = {}; delete app.caps.copilot; localStorage.clear(); });

it.each(['advise', 'run-it'])('defaults to Off and remembers %s only for this project', async level => {
  vi.spyOn(app.client, 'copilotAvailable').mockResolvedValue({ copilot: true });
  render(CopilotChoice, project);
  const select = screen.getByRole('combobox', { name: 'Co-pilot' });
  await waitFor(() => expect(select).toBeEnabled());
  expect(select).toHaveValue('off');
  await fireEvent.change(select, { target: { value: level } });
  expect(stageDevices.chosen.bread.copilot).toBe(level);
  expect(deviceSet('bread')).toEqual([]);
  cleanup();
  render(CopilotChoice, project);
  await waitFor(() => expect(screen.getByRole('combobox')).toHaveValue(level));
});

it('keeps a saved Run it off without a service', async () => {
  stageDevices.chosen = { bread: { copilot: 'run-it' } };
  vi.spyOn(app.client, 'copilotAvailable').mockResolvedValue({ copilot: false });
  render(CopilotChoice, project);
  expect(await screen.findByText(/allow a service or local model/i)).toBeVisible();
  expect(screen.getByRole('combobox')).toBeDisabled();
  expect(screen.getByRole('combobox')).toHaveValue('off');
});

const decision = { id: 'cut:abc', rev: 'a1', action: 'reject' } as const;
const suggestion = { reason: 'The opening repeats.', decision };
it.each(['advise', 'run-it'])('shows the %s report and changes just one decision', async level => {
  const applied = level === 'run-it';
  const seek = vi.fn();
  const report = { level, brief: { topic: 'Making bread', pace: 'Quick' }, suggestions: [suggestion],
    applied: applied ? [{ ...decision, reason: suggestion.reason }] : [], rounds: [[{ time: 3.2, kind: 'audio', reason: 'Quiet here' }]] };
  vi.spyOn(app.client, 'qa').mockResolvedValue({ copilot: report });
  const send = vi.spyOn(app.client, 'applyFeedback').mockResolvedValue({ edits_changed: true } as FeedbackApplied);
  render(CopilotPanel, { ...project, seek });
  await fireEvent.click(await screen.findByText(/Co-pilot/));
  expect(screen.getByText('Making bread')).toBeVisible();
  expect(screen.getByText(suggestion.reason)).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: /0:03/ }));
  expect(seek).toHaveBeenCalledWith(3.2);
  await fireEvent.click(screen.getByRole('button', { name: applied ? 'Undo' : 'Apply' }));
  expect(send).toHaveBeenCalledWith('bread', 'talking-head', { copilot: decision, action: applied ? 'undo' : 'apply' });
  expect(await screen.findByText(/run again/i)).toBeVisible();
});

it('explains a failed service without suggesting the run failed', async () => {
  vi.spyOn(app.client, 'qa').mockResolvedValue({ copilot: { level: 'advise', brief: {}, suggestions: [], applied: [], rounds: [] } });
  render(CopilotPanel, { ...project, seek: vi.fn() });
  expect(await screen.findByText(/no brief/i)).toBeVisible();
});

it.each(['off', 'advise', 'run-it'])('starts a Studio project with %s', async level => {
  Object.assign(app.caps, { copilot: true, new_take: true }); app.capsLoaded = true;
  const { default: NewProject } = await import('../../src/views/NewProject.svelte');
  vi.spyOn(app.client, 'files').mockResolvedValue({
    take: project.take, path: project.take, other: 0, files: [{ name: 'cut.mp4', kind: 'video', size: 123, mtime: 1 }],
  });
  vi.spyOn(app.client, 'profiles').mockResolvedValue([{ name: project.profile, description: 'Presenter' }]);
  vi.spyOn(app.client, 'copilotAvailable').mockResolvedValue({ copilot: true });
  const run = vi.spyOn(app.client, 'run').mockResolvedValue({} as Awaited<ReturnType<typeof app.client.run>>);
  vi.spyOn(app, 'go').mockImplementation(() => {});
  render(NewProject, { take: project.take });
  await screen.findByRole('radio');
  await fireEvent.click(screen.getByText('More'));
  const select = await screen.findByRole('combobox', { name: 'Co-pilot' });
  await waitFor(() => expect(select).toBeEnabled());
  if (level !== 'off') await fireEvent.change(select, { target: { value: level } });
  await waitFor(() => expect(screen.getByRole('button', { name: 'Make the video' })).toHaveAttribute('aria-disabled', 'false'));
  await fireEvent.click(screen.getByRole('button', { name: 'Make the video' }));
  await waitFor(() => expect(run).toHaveBeenCalled());
  expect(run).toHaveBeenCalledWith(project.take, { profile: project.profile, ...(level !== 'off' && { copilot: level }) });
});

it('keeps Off reports out of Review', async () => {
  const qa = vi.spyOn(app.client, 'qa').mockResolvedValue({ pass: true });
  const { container } = render(CopilotPanel, { ...project, seek: vi.fn() });
  await waitFor(() => expect(qa).toHaveBeenCalled());
  expect(container.querySelector('details')).toBeNull();
});

it('offers an advisory correction on the second draft and keeps a conflict unapplied', async () => {
  const correction = { id: 'caption:1234567', rev: 'b1', action: 'change', text: 'Dough' };
  const report = { level: 'run-it', brief: { topic: 'Bread' }, suggestions: [], applied: [], rounds: [
    [], [{ kind: 'caption', reason: 'Fix the spelling.', time: 4, decision: correction }],
  ] };
  vi.spyOn(app.client, 'qa').mockResolvedValue({ copilot: report });
  vi.spyOn(app.client, 'applyFeedback').mockResolvedValue({
    edits_changed: false, conflicts: [{ id: correction.id, message: 'Caption changed.' }],
  } as FeedbackApplied);
  render(CopilotPanel, { ...project, seek: vi.fn() });
  await fireEvent.click(await screen.findByText(/Co-pilot/));
  expect(screen.getByText(/Notes on this cut/)).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
  expect(await screen.findByText('Caption changed.')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
});

const round = { time: 12, weak: 'The card repeats the voice', cause: 'A card too many.', repair: 'Leave out: graphics “Bread”', kept: true, result: 'better', why: ['It is calmer.'], pictures: ['looks/001-before.jpg', 'looks/001-after.jpg'] };
it.each([
  [{ rounds: [round], stopped: '' }, { correct: true, failed: [], weak: [], look: { pictures: 9 } }, /improved one thing: Leave out/, /found nothing weak/],
  [{ rounds: [{ ...round, kept: false, result: 'no better', pictures: undefined }], stopped: '' }, { correct: true, failed: [], weak: [{ reason: 'It starts slowly.' }], look: { pictures: 9 } }, /One change was no better, so nothing changed/, /Still weak: It starts slowly/],
  [{ rounds: [], stopped: '' }, { correct: false, failed: ['sound'], weak: [], look: {} }, /changed nothing/, /did not pass its check. Nobody looked/],
])('says in two lines what the rounds did, and the rest on demand', async (loop, verdict, first, second) => {
  vi.spyOn(app.client, 'qa').mockResolvedValue({ copilot: { level: 'run-it', suggestions: [], applied: [], rounds: [], loop, verdict } });
  render(CopilotPanel, { ...project, seek: vi.fn() });
  expect(await screen.findByText(first)).toBeVisible();
  expect(screen.getByText(second)).toBeVisible();
  if (loop.rounds[0]?.pictures) {
    await fireEvent.click(screen.getByText('Every step'));
    expect(screen.getByRole('img', { name: /^After/ })).toHaveAttribute('src', expect.stringContaining('look/001-after.jpg'));
  }
});
