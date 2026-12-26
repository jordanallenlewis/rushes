import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import EditProof from '../../src/components/EditProof.svelte';
import MissingToolsNotice from '../../src/components/MissingToolsNotice.svelte';
import { app } from '../../src/lib/app.svelte';
import { skillJobs, toolJobs, type JobAttempt, type ToolRow } from '../../src/lib/proof';
import { emptyRun, reduce } from '../../src/lib/runModel';
import type { RushesEvent } from '../../src/lib/types';

const NO_CAPS = { ...app.caps };
afterEach(() => { cleanup(); vi.restoreAllMocks(); app.caps = NO_CAPS; });

const tool = (job: string, status: string, more: Partial<ToolRow> = {}): ToolRow => ({ job, best: 'Best', used: 'Best', status, why: '', fix: '', ready: true, ...more });
const skill = { name: 'hook-writing', form: 'short', sha256: 'abcdef0123456789' };
const attempt = (more: Partial<JobAttempt> = {}): JobAttempt => ({ job: 'plan', service: 'local', model: 'demo', outcome: 'accepted', skills: [skill], ...more });

describe('which tool did each job', () => {
  it('lists the jobs that ran, the second choices first, each with its reason and fix', () => {
    const rows = toolJobs([
      tool('transcription', 'best', { used: 'faster-whisper', version: '1.2.1' }),
      tool('skin retouch', 'off', { used: null }),
      tool('sound effects', 'idle', { used: null }),
      tool('voice clean-up', 'fallback', { used: 'ffmpeg afftdn', why: 'DeepFilterNet is not installed', fix: 'rushes tools install deepfilternet', ready: false }),
    ]);
    expect(rows.map((r) => r.job)).toEqual(['Voice clean-up', 'Transcription']);
    expect(rows[0]).toMatchObject({ tone: 'second', why: 'DeepFilterNet is not installed', missing: true });
    expect(rows[1]).toMatchObject({ tone: 'first', tool: 'faster-whisper', version: '1.2.1', why: '', missing: false });
    expect(toolJobs(undefined)).toEqual([]);
  });
  it('a tool this computer cannot run is listed and asks for nothing', () => {
    const [row] = toolJobs([tool('thumbnails', 'fallback', { used: 'frames from the video', ready: false, fix: 'rushes tools install best (requires a compatible GPU, docs/generate.md)' })]);
    expect(row).toMatchObject({ tone: 'second', missing: false, needs: false });
    render(EditProof, { tools: [row], skills: [] });
    expect(screen.getByTestId('edit-tools')).not.toHaveAttribute('open');
  });
  it('a tool the person chose is told and asks for nothing', () => {
    const [row] = toolJobs([tool('voice clean-up', 'fallback', { used: 'ffmpeg afftdn', chosen: true, why: 'audio.denoise = afftdn', fix: 'set audio.denoise = "auto"' })]);
    expect(row).toMatchObject({ tone: 'chosen', needs: false, missing: false, fix: '' });
    render(EditProof, { tools: [row], skills: [] });
    expect(screen.getByTestId('edit-tools')).not.toHaveAttribute('open');
    expect(screen.getByText('Best or chosen tool for the 1 job')).toBeTruthy();
    expect(screen.getByText('Chosen in your settings')).toBeTruthy();
  });
  it('a job nothing did says so, with a fix no installer has', () => {
    expect(toolJobs([tool('generated B-roll', 'fallback', { used: null, fix: 'run WanGP', ready: false })])[0]).toMatchObject({ tool: 'Not done', tone: 'none', missing: false, fix: 'run WanGP' });
  });
});

describe('which editing skills each AI job had', () => {
  it('names the model, the form and the version of every skill, once per job', () => {
    expect(skillJobs([attempt(), attempt(), attempt({ job: 'review', skills: undefined })])).toEqual([
      { job: 'Content plan', by: 'demo, local', form: 'short form', skills: [{ name: 'hook writing', version: 'abcdef01' }], stopped: false, rules: false },
    ]);
  });
  it('shows the hash of the form each skill used', () => {
    const versions = { ...skill, short_sha256: '123456789', full_sha256: 'fedcba987' };
    for (const short_sha256 of ['123456789', '987654321']) {
      const skills = [{ ...versions, short_sha256 }, { ...versions, name: 'video-use', form: 'full' }];
      expect(skillJobs([attempt({ skills })])[0].skills.map((s) => s.version)).toEqual([short_sha256.slice(0, 8), 'fedcba98']);
    }
  });
  it('a service that had no room does not hide the one that did the job', () => {
    const none = attempt({ outcome: 'no room', skills: [{ ...skill, form: 'none' }] });
    expect(skillJobs([none, attempt({ service: 'cli:codex', model: null, skills: [{ ...skill, form: 'full' }] })])[0]).toMatchObject({ by: 'cli:codex', form: 'in full', stopped: false });
    expect(skillJobs([none, attempt({ outcome: 'stopped', service: 'rules', skills: [{ ...skill, form: 'none' }] })])[0].stopped).toBe(true);
  });
  it('a job no model could do is listed as done by the rules, and an answer of a model wins', () => {
    const rules = attempt({ service: 'rules', model: null, outcome: 'fallback', skills: [] });
    const rows = skillJobs([attempt({ outcome: 'failed' }), rules]);
    expect(rows).toEqual([{ job: 'Content plan', by: '', form: '', skills: [], stopped: false, rules: true }]);
    expect(skillJobs([rules, attempt()])[0].rules).toBe(false);
    render(EditProof, { tools: [], skills: rows });
    expect(screen.getByText('No answer of a model could be used. The rules decided.')).toBeTruthy();
    expect(screen.getByTestId('edit-skills')).not.toHaveAttribute('open');
  });
  it('has a plain name for every job', () => {
    for (const job of ['storyboard', 'notes', 'agent']) expect(skillJobs([attempt({ job })])[0].job).not.toBe(job);
  });
});

it('the result opens by itself on a second choice and offers one install with sizes and licences first', async () => {
  app.caps = { ...NO_CAPS, setup: true };
  const plan = vi.spyOn(app.client, 'setupTools').mockResolvedValue({ items: [{ id: 'yunet', name: 'YuNet', size: '0.2 MB', licence: 'MIT' }], guides: [] });
  const start = vi.spyOn(app.client, 'installBest').mockResolvedValue({ run_id: 'i', take: 'setup', profile: 'tools', state: 'done' });
  render(EditProof, { tools: toolJobs([tool('face finding', 'fallback', { used: 'MediaPipe', ready: false, fix: 'rushes tools install best' }), tool('transcription', 'best')]), skills: skillJobs([attempt()]) });
  expect(screen.getByTestId('edit-tools')).toHaveAttribute('open');
  expect(screen.getByText('1 of 2 jobs without the best tool')).toBeVisible();
  expect(screen.getByTestId('edit-skills')).not.toHaveAttribute('open');
  await fireEvent.click(screen.getByRole('button', { name: 'Install missing tools…' }));
  expect(await screen.findByText('0.2 MB, MIT')).toBeVisible();
  expect(start).not.toHaveBeenCalled();
  plan.mockResolvedValue({ items: [], guides: [] });
  await fireEvent.click(screen.getByRole('button', { name: 'Install it' }));
  expect(await screen.findByText('Installation complete. Repeat the edit to use them.')).toBeVisible();
  expect(start).toHaveBeenCalledTimes(1);
});

it('a run says at its start which jobs have no first choice', () => {
  const missing = { jobs: [{ job: 'face finding', tool: 'YuNet', fix: 'rushes tools install best' }], fix: 'rushes tools install best' };
  const start = { type: 'run_start', run: 'r', seq: 0, t: 1, stage: null, take: 't', profile: 'p', stages: ['analyze'], missing_tools: missing } as unknown as RushesEvent;
  expect(reduce(emptyRun(), start).missingTools).toEqual(missing);
  render(MissingToolsNotice, { missing });
  expect(screen.getByText('1 job does without the best tool in this edit')).toBeVisible();
});

it('the notice at the start keeps the fix of a job that the installer does not get', () => {
  const best = 'rushes tools install best';
  const missing = { jobs: [
    { job: 'face finding', tool: 'YuNet', fix: best },
    { job: 'generated music', tool: 'a music generator', fix: 'set up a service that makes music (docs/generate.md)' },
    { job: 'speaker cut-out', tool: 'BiRefNet cut-out', fix: 'rushes models fetch birefnet-hr-matting (requires a download of its own)' },
  ], fix: best };
  render(MissingToolsNotice, { missing });
  expect(screen.getByText('set up a service that makes music (docs/generate.md)')).toBeInTheDocument();
  expect(screen.getByText(/birefnet-hr-matting/)).toBeInTheDocument();
  expect(screen.queryByText(best)).toBeNull();
});
