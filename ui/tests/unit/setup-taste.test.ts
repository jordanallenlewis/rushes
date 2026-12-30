import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { PROFILE_QUESTIONS } from '../../mock/profile-builder.mjs';
import Privacy from '../../src/components/setup/Privacy.svelte';
import Taste from '../../src/components/setup/Taste.svelte';
import { ApiError } from '../../src/lib/api';
import { app } from '../../src/lib/app.svelte';
import { AutonomyState } from '../../src/lib/autonomy.svelte';
import { hub } from '../../src/lib/hub.svelte';
import { keyOf, type ModelOption, type ModelRow } from '../../src/lib/localModels';
import { profileStore } from '../../src/lib/profiles.svelte';
import { downloads } from '../../src/lib/setupDownloads.svelte';
import { SetupTaste, setupTaste } from '../../src/lib/setupTaste.svelte';
import type { ProfileRow } from '../../src/lib/types';

const rows: ProfileRow[] = [
  { name: 'talking-head', description: '', facts: { 'skin.enabled': true } },
  { name: 'screen-tutorial', description: '' }, { name: 'short-vertical', description: '' },
  { name: 'my-talking-head', description: '' },
  { name: 'kept', description: '', captionLock: 'Subtitles are locked.', facts: { 'captions.mode': 'off' } },
];
beforeEach(() => {
  app.caps.profile_keys = true;
  vi.spyOn(app.client, 'stylesDrawn').mockResolvedValue(rows);
  vi.spyOn(app.client, 'profileQuestions').mockResolvedValue(PROFILE_QUESTIONS);
});
afterEach(() => {
  cleanup(); vi.restoreAllMocks(); profileStore.made = {}; hub.state = null;
  downloads.advice = undefined; downloads.picks = {};
  delete app.caps.scan_ocr; delete app.caps.scan_gitleaks;
  delete app.caps.profile_keys; delete app.caps.hub;
});

it('saves the previewed choices as a fresh private taste and skips an unchanged copy', async () => {
  const taste = new SetupTaste();
  await taste.load({ language: 'es', review: 'guided' });
  const preview = vi.spyOn(app.client, 'profileDraft').mockResolvedValue({ toml: 'checked', errors: [] });
  const save = vi.spyOn(app.client, 'profileSave').mockResolvedValue({ name: 'my-talking-head-2', path: '' });
  expect(taste.facts['skin.enabled']).toBe(false);
  expect(taste.facts['captions.position']).toBe(0.879);
  expect(taste.facts['captions.highlight']).toBe('spoken');
  expect(taste.draft?.set).toMatchObject({ 'review.level': 'guided', 'transcribe.language': 'es' });
  taste.subtitles = 'shorts';
  taste.options.answers.brand_font_family = 'Anton';
  const draft = taste.draft!;
  expect(draft.answers.name).toBe('My Talking head 2');
  expect(taste.facts['captions.burn']).toBe(false);
  expect(await taste.save()).toBe(true);
  expect(preview).toHaveBeenCalledWith(draft.answers, draft.set);
  expect(save).toHaveBeenCalledWith(draft.answers, false, draft.set, 'talking-head');
  expect(taste.profile).toBe('my-talking-head-2');
  await taste.save();
  expect(save).toHaveBeenCalledTimes(1);
  taste.language = 'auto';
  expect(taste.draft?.set).not.toHaveProperty('transcribe.language');
  expect(taste.draft?.answers.name).toBe('My Talking head 3');
});

it('keeps an existing taste and its locks, including after setup is opened again', async () => {
  const taste = new SetupTaste();
  const save = vi.spyOn(app.client, 'profileSave');
  await taste.load({ profile: 'kept', subtitles: 'on', language: 'de' });
  expect(taste.subtitles).toBe('off');
  expect(taste.draft).toBeNull();
  expect(await taste.save()).toBe(true);
  expect(save).not.toHaveBeenCalled();
  taste.reset();
  expect(taste.profile).toBe('talking-head');
  expect(taste.language).toBe('de');
});

it('stays editable after validation fails and can defer a missing builder', async () => {
  const taste = new SetupTaste();
  await taste.load({});
  const save = vi.spyOn(app.client, 'profileSave');
  vi.spyOn(app.client, 'profileDraft').mockResolvedValueOnce({ toml: null, errors: ['Font missing'] }).mockRejectedValue(new ApiError(403, null));
  await expect(taste.save()).rejects.toThrow('Font missing');
  expect(await taste.save()).toBe(false);
  expect(save).not.toHaveBeenCalled();
  expect(taste.draft).not.toBeNull();
});

it('does not overwrite a review choice on another taste', () => {
  const choice = new AutonomyState();
  choice.know([{ name: 'kept', level: 'guided' }]);
  choice.profile = 'kept'; choice.set('hands-on');
  choice.setDefault('guided');
  expect(choice.of('kept')).toBe('hands-on');
  expect(choice.of('new')).toBe('guided');
});

it('uses local example pictures and only loads the web library on request', async () => {
  app.caps.hub = true;
  hub.state = { enabled: true, signed_in: true, account: true, permissions: ['saved'], here: true, address: '', handle: '', signin: null, profiles: {} };
  const read = vi.spyOn(hub, 'readLibrary').mockResolvedValue();
  await setupTaste.load({});
  const { container } = render(Taste, { change: true });
  expect(container.querySelector('figure img')?.getAttribute('src')).toMatch(/subject\.jpg/);
  expect(screen.getByRole('radio', { name: /Talking head/ })).toBeChecked();
  expect(read).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByRole('button', { name: 'Load saved tastes' }));
  expect(read).toHaveBeenCalledWith('saved');
  await fireEvent.click(screen.getByRole('radio', { name: /Screen tutorial/ }));
  expect(container.querySelector('figure img')?.getAttribute('src')).toMatch(/plate\.jpg/);
  await fireEvent.change(screen.getByLabelText('Position'), { target: { value: 'top' } });
  expect(setupTaste.facts['captions.position']).toBe(0.16);
});

it('shows a readable highlight and accounts for the model needed by a cutout', async () => {
  await setupTaste.load({});
  render(Taste, { change: true });
  await fireEvent.input(screen.getByLabelText('Highlight colour'), { target: { value: '#111111' } });
  expect(screen.getByRole('status')).toHaveTextContent('hard to read');
  await fireEvent.click(screen.getByRole('button', { name: 'Use yellow' }));
  expect(setupTaste.facts['brand_values.accent_color']).toBe('#ffd400');
  await fireEvent.click(screen.getByText('Picture and sound'));
  await fireEvent.change(screen.getByLabelText('Camera shape'), { target: { value: 'cutout' } });
  expect(setupTaste.draft?.set['matte.enabled']).toBe(true);
  expect(setupTaste.facts['camoverlay.style']).toBe('cutout');
});

it('keeps Standard selected, offers the measured cost and saves Best edge only on request', async () => {
  function show(edge: ModelOption['edge'], engine = 'matte/birefnet') {
    const current = { computer: 'local', engine, name: 'BiRefNet Portrait', edge, speed: 834, evidence: 'Estimated' } as ModelOption;
    const row = { job: 'matte', enabled: true, origin: 'manual', current, options: [current] } as ModelRow;
    downloads.advice = { rows: [row], devices: [], languages: [], tools: [] };
  }
  await setupTaste.load({});
  show({ suggest: false, extra: null, ratio: null });
  render(Taste, { change: true });
  await fireEvent.click(screen.getByText('Picture and sound'));
  expect(screen.queryByLabelText('Cutout edge')).toBeNull();
  await fireEvent.change(screen.getByLabelText('Camera shape'), { target: { value: 'cutout' } });
  expect(screen.getByLabelText('Cutout edge')).toHaveValue('standard');
  expect(screen.getByText(/after you try Best edge/)).toBeVisible();
  expect(screen.queryByText(/suggests Best edge|834|times as long/)).toBeNull();
  show({ suggest: true, extra: 1.25, ratio: null });
  expect(await screen.findByText(/suggests Best edge/)).toHaveTextContent('1.25 seconds');
  expect(setupTaste.draft?.set['matte.params.edge']).toBeUndefined();
  await fireEvent.change(screen.getByLabelText('Cutout edge'), { target: { value: 'best' } });
  expect(setupTaste.draft?.set['matte.params.edge']).toBe('best');
  show({ suggest: true, extra: 1.25, ratio: 3.5 });
  expect(await screen.findByText(/3.5 times as long/)).toHaveTextContent('this computer');
  await fireEvent.change(screen.getByLabelText('Cutout edge'), { target: { value: 'standard' } });
  expect(setupTaste.draft?.set['matte.params.edge']).toBe('standard');
  show(undefined, 'matte/mediapipe');
  await screen.findByText(/Best edge needs BiRefNet/);
  expect(screen.queryByLabelText('Cutout edge')).toBeNull();
});

it('offers local BiRefNet beside automatic MediaPipe and keeps paired computer choices separate', async () => {
  const cpu = { computer: 'local', engine: 'matte/mediapipe', model: 'multiclass' } as ModelOption;
  const local = { computer: 'local', engine: 'matte/birefnet', model: 'portrait', name: 'BiRefNet Portrait',
    edge: { suggest: true, ratio: 3.7, extra: null } } as ModelOption;
  const remote = { ...local, computer: 'other', edge: undefined };
  function show(current: ModelOption, options = [remote, local, cpu]) {
    const row = { job: 'matte', enabled: true, origin: 'automatic', current, options } as ModelRow;
    downloads.advice = { rows: [row], devices: [], languages: [], tools: [] };
  }
  await setupTaste.load({});
  show(cpu);
  render(Taste, { change: true });
  await fireEvent.click(screen.getByText('Picture and sound'));
  await fireEvent.click(screen.getByLabelText('Blur background'));
  expect(screen.getByLabelText('Cutout edge')).toHaveValue('standard');
  expect(screen.getByText(/suggests Best edge/)).toHaveTextContent('BiRefNet Portrait');
  expect(screen.getByText(/3.7 times as long/)).toHaveTextContent('this computer');
  expect(downloads.picks).toEqual({});
  expect(setupTaste.draft?.set['matte.params.edge']).toBeUndefined();
  downloads.picks = { matte: keyOf(cpu) };
  await screen.findByText(/Best edge needs BiRefNet/);
  expect(screen.queryByLabelText('Cutout edge')).toBeNull();
  downloads.picks = {};
  show(cpu, [remote, cpu]);
  await screen.findByText(/Best edge needs BiRefNet/);
  expect(screen.queryByLabelText('Cutout edge')).toBeNull();
  show(remote);
  // Setup keeps an automatic suggestion local until the other computer is explicitly chosen.
  expect(downloads.rows.selected[0].option).toBe(local);
  expect(await screen.findByText(/3.7 times as long/)).toHaveTextContent('this computer');
  downloads.picks = { matte: keyOf(remote) };
  await screen.findByText(/other computer/);
  expect(screen.queryByText(/suggests Best edge|times as long/)).toBeNull();
  expect(downloads.picks).toEqual({ matte: keyOf(remote) });
});

it('offers the built-in suggestion when a saved taste has been removed', async () => {
  const taste = new SetupTaste();
  await taste.load({ profile: 'removed', subtitles: 'off' });
  expect(taste.missing).toBe(true);
  expect(taste.profile).toBe('talking-head');
  expect(taste.subtitles).toBe('off');
  taste.select('screen-tutorial');
  expect(taste.missing).toBe(false);
});

it('keeps platform and quality settings in the draft and only resizes when asked', async () => {
  await setupTaste.load({});
  render(Taste, { change: true });
  await fireEvent.click(screen.getByText('Platform and quality checks'));
  await fireEvent.change(screen.getByLabelText('Platform'), { target: { value: 'tiktok' } });
  expect(setupTaste.facts['render.width']).toBe(1920);
  await fireEvent.click(screen.getByRole('button', { name: 'Make upright' }));
  expect(setupTaste.facts['render.width']).toBe(1080);
  await fireEvent.change(screen.getByLabelText('Picture quality alert'), { target: { value: '95' } });
  await fireEvent.change(screen.getByLabelText('Tags'), { target: { value: 'film, lumière' } });
  expect(setupTaste.draft?.set).toMatchObject({ platforms: 'tiktok', 'qa.min_vmaf': 95, 'package.tags': 'film, lumière' });
});

it('can cut a flagged sentence but only offers screen checks where available', async () => {
  await setupTaste.load({});
  render(Taste, { change: true });
  await fireEvent.click(screen.getByText('Privacy checks'));
  expect(screen.queryByRole('checkbox', { name: /Read and blur/ })).toBeNull();
  const onHit = screen.getByLabelText('When speech looks private');
  expect(onHit).toHaveValue('fail');
  await fireEvent.change(onHit, { target: { value: 'cut' } });
  expect(setupTaste.draft?.set['scan.on_hit']).toBe('cut');
  app.caps.scan_ocr = true;
  await fireEvent.click(await screen.findByRole('checkbox', { name: /Read and blur/ }));
  expect(setupTaste.draft?.set['scan.ocr']).toBe(true);
  expect(setupTaste.draft?.set).not.toHaveProperty('scan.words');
});

it('helps prepare a manual blur without sending or saving anything', async () => {
  const request = vi.spyOn(globalThis, 'fetch');
  const { container } = render(Privacy);
  await fireEvent.click(screen.getByText('What privacy checks can miss'));
  await fireEvent.click(screen.getByText('Blur an area by hand'));
  const width = screen.getByRole('spinbutton', { name: 'Width (%)' });
  await fireEvent.input(width, { target: { value: '97' } });
  expect(screen.getByRole('status')).toHaveTextContent('inside the picture');
  await fireEvent.input(width, { target: { value: '25' } });
  expect(container.querySelector('details:last-child > code')).toHaveTextContent('"w":0.25');
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(request).not.toHaveBeenCalled();
});

it('uses the same bundled font in the preview and the saved answers', async () => {
  await setupTaste.load({});
  const { container } = render(Taste, { change: true });
  await fireEvent.change(screen.getByLabelText('Font'), { target: { value: 'Abril Fatface' } });
  expect(container.querySelector<HTMLElement>('figure .line')?.style.fontFamily).toContain('Abril Fatface');
  expect(setupTaste.draft?.answers.brand_font_family).toBe('Abril Fatface');
});

it('keeps tastes with private assets read-only without passing the paths to the builder', async () => {
  const taste = new SetupTaste();
  const save = vi.spyOn(app.client, 'profileSave');
  const draft = vi.spyOn(app.client, 'profileDraft');
  for (const file of ['intro', 'outro', 'brand_font_file']) {
    profileStore.made['my-talking-head'] = {
      answers: { base_profile: 'talking-head', brand_font_family: 'Inter', [file]: 'private-file' },
      set: { 'review.level': 'guided', 'skin.enabled': false },
    };
    await taste.load({ profile: 'my-talking-head' });
    expect(taste.profile).toBe('my-talking-head');
    expect(taste.editable).toBe(false);
    expect(taste.draft).toBeNull();
    expect(await taste.save()).toBe(true);
  }
  expect(save).not.toHaveBeenCalled();
  expect(draft).not.toHaveBeenCalled();
});
