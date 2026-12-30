import { render } from '@testing-library/svelte';
import { tick } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import CatalogueUpdates from '../../src/components/CatalogueUpdates.svelte';
import { app } from '../../src/lib/app.svelte';
import { notices } from '../../src/lib/notices.svelte';
import { shell } from '../../src/lib/shell.svelte';
import { tools } from '../../src/lib/tools.svelte';
import type { Catalogue, Told, VersionState } from '../../src/lib/updateModel';
import { Updates, updates } from '../../src/lib/updates.svelte';

const day = 86_400_000;
const here: VersionState = {
  version: '0.4.2', build: '', system: 'Test', method: 'pip', how: '', command: '', auto: true, checked: null,
  newest: null, newer: false, summary: '', url: '', notes: '', why: null, page: null, here: true,
};
const saved: Catalogue = {
  owner: true, revision: 'a'.repeat(64), checked: null, attempted: null, why: null,
  items: [{ id: 'graphics/cinetic', kind: 'plugin', name: 'Cinetic', installed: '3.0.0', version: '3.1.0',
    notes: '', reason: '', download_bytes: 502, previous: null, update: true, pinned: false, later: false }],
};
const studio = () => {
  const u = new Updates();
  u.go = vi.fn();
  return u;
};

it('shows an unavailable list as a status and still flags a rejected list', async () => {
  updates.catalogue = { ...saved, items: [], why: 'Rushes could not get the signed list. You can keep working.' };
  const view = render(CatalogueUpdates);
  try {
    expect(view.getByText(/unavailable right now/)).not.toHaveClass('issue');
    expect(view.queryByText(/No verified list yet/)).toBeNull();
    updates.catalogue = { ...updates.catalogue, checked: 1 };
    await tick();
    expect(view.getByText(/Last verified list/)).toBeVisible();
    updates.catalogue = { ...saved, items: [], why: 'Rushes could not verify the signed list.' };
    await tick();
    expect(view.getByText(/could not verify/)).toHaveClass('issue');
  } finally {
    view.unmount();
    updates.catalogue = null;
  }
});

describe('one signed list per day in the open studio', () => {
  let stop: () => void;
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(app.client, 'engine').mockResolvedValue(here);
    vi.spyOn(app.client, 'checkUpdates').mockResolvedValue(here);
    vi.spyOn(app.client, 'catalogue').mockResolvedValue(saved);
    vi.spyOn(app.client, 'checkCatalogue').mockImplementation(async () => ({ ...saved, attempted: Math.floor(Date.now() / 1000) }));
    notices.list = [];
  });
  afterEach(() => {
    stop?.();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
    notices.list = [];
    shell.doing = null;
  });
  it('checks once at start and once a day while open, including after a failed attempt', async () => {
    vi.mocked(app.client.checkCatalogue).mockRejectedValueOnce(new Error('no answer'));
    const u = studio();
    stop = u.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.client.checkCatalogue).toHaveBeenCalledWith(true, { offline: false, metered: false });
    expect(u.problem).toContain('did not finish');
    expect(u.catalogue).toEqual(saved);
    await vi.advanceTimersByTimeAsync(day - 1);
    expect(app.client.checkCatalogue).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(app.client.checkCatalogue).toHaveBeenCalledTimes(2);
    expect(u.problem).toBe('');
    stop();
    await vi.advanceTimersByTimeAsync(day);
    expect(app.client.checkCatalogue).toHaveBeenCalledTimes(2);
  });
  it('respects the previous start and waits for an idle moment', async () => {
    vi.mocked(app.client.catalogue).mockResolvedValue({ ...saved, attempted: (Date.now() - day + 60_000) / 1000 });
    stop = studio().start();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.client.checkCatalogue).not.toHaveBeenCalled();
    shell.doing = 'Making a storyboard';
    await vi.advanceTimersByTimeAsync(60_000);
    expect(app.client.checkCatalogue).not.toHaveBeenCalled();
    shell.doing = null;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(app.client.checkCatalogue).toHaveBeenCalledTimes(1);
  });
  it('retries at idle if the engine received a paired job before the first check', async () => {
    vi.mocked(app.client.checkCatalogue).mockResolvedValueOnce(saved); // no attempted time
    stop = studio().start();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.client.checkCatalogue).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(180_000);
    expect(app.client.checkCatalogue).toHaveBeenCalledTimes(2);
  });
  it.each([
    { onLine: false }, { onLine: true, connection: { metered: true } }, { onLine: true, connection: { saveData: true } },
  ])('respects the connection, then checks on reconnect %j', async (network) => {
    vi.stubGlobal('navigator', network);
    const u = studio();
    stop = u.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.client.checkCatalogue).not.toHaveBeenCalled();
    expect(app.client.checkUpdates).not.toHaveBeenCalled();
    expect(u.catalogue).toEqual(saved);
    vi.stubGlobal('navigator', { onLine: true });
    window.dispatchEvent(new Event('online'));
    expect(app.client.checkCatalogue).toHaveBeenCalledTimes(1);
    expect(app.client.checkUpdates).toHaveBeenCalledTimes(1);
  });
  it('keeps a manual check separate from the switch', async () => {
    vi.mocked(app.client.engine).mockResolvedValue({ ...here, auto: false });
    const u = studio();
    stop = u.start();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(app.client.checkCatalogue).not.toHaveBeenCalled();
    expect(app.client.checkUpdates).not.toHaveBeenCalled();
    await u.check();
    expect(app.client.checkCatalogue).toHaveBeenCalledWith(false, { offline: false, metered: false });
    expect(app.client.checkUpdates).toHaveBeenCalledTimes(1);
  });
  it('waits for the desktop to say whether it can ask', async () => {
    vi.stubGlobal('__RUSHES_UPDATES__', 'test');
    vi.mocked(app.client.engine).mockResolvedValue({ ...here, method: 'menu' });
    const u = studio();
    stop = u.start();
    await vi.advanceTimersByTimeAsync(0);
    const state = { phase: 'idle', auto: false } as Told;
    u.hear(state);
    expect(app.client.checkCatalogue).not.toHaveBeenCalled();
    u.hear({ ...state, auto: true });
    expect(app.client.checkCatalogue).toHaveBeenCalledTimes(1);
    expect(app.client.checkUpdates).not.toHaveBeenCalled();
  });
  it('keeps a packaged desktop opt-out until the menu switch changes', async () => {
    vi.stubGlobal('__RUSHES_UPDATES__', 'test');
    vi.spyOn(app.client, 'autoUpdates').mockResolvedValue(here);
    const u = studio();
    stop = u.start();
    await vi.advanceTimersByTimeAsync(0);
    const state = { phase: 'cannot', auto: false } as Told;
    u.hear(state);
    expect(u.auto).toBe(false);
    expect(app.client.checkCatalogue).not.toHaveBeenCalled();
    expect(app.client.checkUpdates).not.toHaveBeenCalled();
    u.hear({ ...state, auto: true });
    await vi.advanceTimersByTimeAsync(0);
    expect(app.client.autoUpdates).toHaveBeenCalledWith(true);
    expect(app.client.checkCatalogue).toHaveBeenCalledTimes(1);
    expect(app.client.checkUpdates).toHaveBeenCalledTimes(1);
  });
  it('keeps one quiet notice, skipping later and pinned versions', async () => {
    const u = studio();
    stop = u.start();
    await vi.advanceTimersByTimeAsync(0);
    u.tell();
    expect(notices.cards).toEqual([]);
    expect(notices.find('catalogue')).toMatchObject({ quiet: true, topic: 'updates', text: 'An update is available for Cinetic.' });
    notices.readAll();
    u.tell();
    expect(notices.unread).toBe(0);
    u.catalogue = { ...saved, items: [{ ...saved.items[0], later: true }, { ...saved.items[0], id: 'other', pinned: true }] };
    u.tell();
    expect(notices.find('catalogue')).toBeUndefined();
    expect(u.line?.news).toBe('');
  });
  it('does not perform checks on another computer', async () => {
    vi.mocked(app.client.engine).mockResolvedValue({ ...here, here: false });
    const u = studio();
    stop = u.start();
    await vi.advanceTimersByTimeAsync(0);
    await u.check();
    expect(app.client.catalogue).not.toHaveBeenCalled();
    expect(app.client.checkCatalogue).not.toHaveBeenCalled();
    expect(app.client.checkUpdates).not.toHaveBeenCalled();
  });
  it('retries the exact approved list and checks the connection again', async () => {
    const apply = vi.spyOn(app.client, 'applyUpdate').mockRejectedValue(new Error('Review the versions.'));
    vi.stubGlobal('navigator', { onLine: false });
    const choice = { id: 'all', action: 'update', revision: saved.revision };
    await tools.update('all', saved.revision);
    expect(apply).toHaveBeenCalledWith(choice, true);
    vi.stubGlobal('navigator', { onLine: true });
    await tools.retry();
    expect(apply).toHaveBeenLastCalledWith(choice, false);
  });
});
