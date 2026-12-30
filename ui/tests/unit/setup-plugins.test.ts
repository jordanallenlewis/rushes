import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/svelte';
import PluginChoice from '../../src/components/PluginChoice.svelte';
import PluginSettings from '../../src/components/PluginSettings.svelte';
import PluginExamples from '../../src/components/setup/PluginExamples.svelte';
import { app } from '../../src/lib/app.svelte';
import { planPlugins } from '../../src/lib/setupPlugins';
import { SetupDownloads } from '../../src/lib/setupDownloads.svelte';
import { tools } from '../../src/lib/tools.svelte';
import type { Plugin } from '../../src/lib/types';

const fresh = {
  id: 'graphics/cinetic', setup_eligible: true, setup_suggested: true, setup_disk: 1, setup_available_bytes: 200,
  installable: true, ready: false, download_bytes: 20, installed_estimate_bytes: 40, temp_bytes: 30,
} as Plugin;
const ready = { ...fresh, id: 'graphics/bloodshot', installable: false, ready: true };
const other = { ...fresh, id: 'graphics/hyperframes' };
const storage = { ram: 16, desktop: true, disks: [{ label: 'Models', path: '', disk: 1, free: 200, ok: true }] };
const online = { offline: false, metered: false };

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it.each([
  ['cinetic', 11, 13057338, '14 MB'],
  ['cinetic', 11, 16664556, '17 MB'],
  ['hyperframes', 13, 199565356, '200 MB'],
  ['hyperframes', 13, 165309753, '166 MB'],
] as const)('names the supported systems and local download for %s in Setup and Settings (case %#)', async (name, floor, bytes, size) => {
  const plugin = {
    ...fresh, id: 'graphics/' + name, name, systems: ['linux-x64', 'win-x64', 'darwin-arm64'],
    dependencies: [], download_bytes: bytes, setup_available_bytes: 2e9,
  };
  const label = `Linux x64, Windows x64, Mac with Apple silicon (macOS ${floor} or newer)`;
  const plan = planPlugins([plugin], undefined, undefined, 0, online);
  render(PluginExamples, { plan, onchange: vi.fn(), disabled: false });
  const extras = screen.getByRole('group', { name: 'Plugins for new projects' });
  expect(extras).toHaveTextContent(label);
  expect(extras).toHaveTextContent(size + ' to download');
  vi.spyOn(app.client, 'plugins').mockResolvedValue({ owner: true, plugins: [plugin] });
  render(PluginSettings);
  const row = await screen.findByRole('region', { name });
  expect(row).toHaveTextContent(label);
  expect(row).toHaveTextContent(size + ' to download');
});

it.each([
  [706345, 706661, ''],
  [602217, 0, 'The Bloodshot package for this system is not yet available for download.'],
  [0, 0, 'Bloodshot has no package for this system and processor.'],
] as const)('shows the processor film and its size only where available (%i bytes installed)', async (installed, download, reason) => {
  const film = {
    ...fresh, id: 'graphics/bloodshot', name: 'Bloodshot', systems: ['linux-x64', 'win-x64', 'darwin-arm64'],
    dependencies: ['NumPy'], backends: ['cpu'], installable: !reason, reason,
    installed_estimate_bytes: installed, download_bytes: download,
  };
  vi.spyOn(app.client, 'plugins').mockResolvedValue({ owner: true, plugins: [film] });
  render(PluginSettings);
  const row = await screen.findByRole('region', { name: 'Bloodshot' });
  expect(row).toHaveTextContent('Linux x64, Windows x64, Mac with Apple silicon');
  expect(row).toHaveTextContent('This plugin runs on the processor without a graphics card.');
  if (film.installable) {
    expect(row).toHaveTextContent('About 707 KB to download');
    expect(screen.getByRole('button', { name: 'Install' })).toBeVisible();
  } else {
    expect(row).toHaveTextContent(film.reason);
    expect(row).not.toHaveTextContent(/to download|after installation/);
    expect(screen.queryByRole('button', { name: 'Install' })).toBeNull();
  }
});

it.each([
  [706661, 'Install here · 707 KB'], [0, 'Install here'],
] as const)('shows only the download still needed on the storyboard (%i bytes)', (size, name) => {
  const film = { id: 'graphics/bloodshot', name: 'Bloodshot', params: {}, installable: true, download_bytes: size };
  const b = {
    answer: { plugins: { scene: film }, plugin_owner: true },
    entries: { 'beats/scene/plugin': { id: film.id, decision: 'use' } }, settled: true, poster: () => null,
  };
  render(PluginChoice, { b: b as never, id: 'scene', readOnly: false });
  expect(screen.getByRole('button', { name })).toBeEnabled();
});

it('includes installed plugins without charging for their files and preserves an empty selection', () => {
  const rows = [fresh, ready];
  expect(planPlugins(rows, undefined, storage, 0, online)).toMatchObject({
    ids: [fresh.id, ready.id], bytes: 20, pending: [fresh],
  });
  expect(planPlugins(rows, [], storage, 0, online)).toMatchObject({ ids: [], bytes: 0, pending: [] });
  expect(planPlugins(rows, [ready.id], storage, 0, online)).toMatchObject({ ids: [ready.id], bytes: 0, pending: [] });
});

it('reserves room for models, downloads, installation and temporary files on the same disk', () => {
  const rows = [fresh, other, ready];
  const limited = planPlugins(rows, undefined, storage, 80, online);
  expect(limited.ids).toEqual([fresh.id, ready.id]);
  expect(limited.rows[1].blocked).toMatch(/disk space/);
  expect(planPlugins(rows, [ready.id], storage, 80, online).rows[1].blocked).toBe('');
  expect(planPlugins(rows, [other.id, ready.id], storage, 80, online).ids).toEqual([other.id, ready.id]);
  expect(planPlugins(rows, undefined, storage, 180, online).ids).toEqual([]);
  expect(planPlugins([{ ...other, setup_disk: 2 }], undefined, storage, 180, online).ids).toEqual([other.id]);
});

it('reconsiders smaller plugins when the local models displace a larger suggestion', () => {
  const small = { ...other, id: ready.id, setup_suggested: false, temp_bytes: 5, installed_estimate_bytes: 5 };
  const rows = [fresh, other, small];
  expect(planPlugins(rows, undefined, storage, 0, online).ids).toEqual([fresh.id, other.id]);
  expect(planPlugins(rows, undefined, storage, 80, online).ids).toEqual([fresh.id, small.id]);
  expect(planPlugins(rows, [fresh.id, other.id], storage, 80, online).ids).toEqual([fresh.id]);
});

it('rejects unsupported computers and stale picks, and never silently opts in a personal copy', () => {
  const unavailable = { ...fresh, setup_suggested: false, setup_eligible: false, setup_reason: 'No tested build.' };
  const personal = { ...other, personal: true, setup_suggested: false };
  const rows = [unavailable, personal];
  expect(planPlugins(rows, undefined, storage, 0, online).ids).toEqual([]);
  const chosen = planPlugins(rows, [fresh.id, other.id], storage, 0, online);
  expect(chosen.ids).toEqual([other.id]);
  expect(chosen.rows[0].blocked).toBe('No tested build.');
});

it('uses installed tools offline or metered and stops pending installs if the connection changes', async () => {
  for (const connection of [{ ...online, offline: true }, { ...online, metered: true }]) {
    expect(planPlugins([fresh, ready], undefined, storage, 0, connection).ids).toEqual([ready.id]);
  }
  const queue = new SetupDownloads();
  const refresh = vi.spyOn(queue, 'checkPlugins').mockResolvedValue();
  const start = vi.spyOn(tools, 'installPlugin').mockImplementation(async () => {
    vi.stubGlobal('navigator', { onLine: false });
    return 'done';
  });
  await queue.installPlugins([fresh, other]);
  expect(start).toHaveBeenCalledExactlyOnceWith(fresh.id);
  expect(refresh).toHaveBeenCalledOnce();
  expect(queue.active).toBe(false);
});

it('waits for the selected runtime and skips all remaining plugins after cancellation', async () => {
  const queue = new SetupDownloads();
  const newRuntime = { id: 'test', name: 'Test', jobs: ['speech'], licence: 'MIT', size: 50 };
  let finish!: (ok: boolean) => void;
  vi.spyOn(tools, 'installRuntimes').mockImplementation(() => new Promise(resolve => finish = resolve));
  vi.spyOn(queue, 'rows', 'get').mockReturnValue({ runtimes: [newRuntime] } as typeof queue.rows);
  vi.spyOn(queue, 'checkPlugins').mockResolvedValue();
  const start = vi.spyOn(tools, 'installPlugin').mockResolvedValue('cancelled');
  void queue.installMissing();
  const done = queue.installPlugins([fresh, other]);
  expect(start).not.toHaveBeenCalled();
  finish(false);
  await done;
  expect(start).toHaveBeenCalledExactlyOnceWith(fresh.id);
});
