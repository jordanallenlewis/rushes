import { beforeEach, describe, expect, it, vi } from 'vitest';
import { app, hashFor, parseHash } from '../../src/lib/app.svelte';
import { keepWaiting, readWaiting } from '../../src/lib/conversation';
import { hostedText, Mesh } from '../../src/lib/mesh.svelte';
import type { MeshDevice, Take } from '../../src/lib/types';

const ID = 'a1b2c3d4e5f60718';
const take = (name: string): Take => ({ take: name, path: name, videos: ['a.mp4'], profiles: [], runs: [] });
const device = (o: Partial<MeshDevice> = {}): MeshDevice => ({ device: ID, worker: 'w', name: 'Edit suite', state: 'ready', level: 'full', version: '0.4.5', update: null, hosted_ai: true, own: true, seen: 1, capabilities: { upload: true, new_take: true }, takes: [take('trip')], ...o });

describe('the address of a project on another device', () => {
  it('goes there and back', () => {
    for (const r of [{ view: 'review', take: 'My trip', profile: 'vlog' }, { view: 'new', take: 'My trip', profile: 'talking-head' }] as const) {
      const hash = hashFor({ ...r, device: ID });
      expect(hash.startsWith(`#/on/${ID}/`)).toBe(true);
      expect(parseHash(hash)).toEqual({ ...r, device: ID });
    }
    expect(parseHash(hashFor({ view: 'new', take: 'x', profile: 'vlog', section: 'footage', device: ID }))).toEqual({ view: 'new', take: 'x', profile: 'vlog', section: 'footage', device: ID });
  });
  it('is dropped by every page that is not a project, and an address that names no device is the list', () => {
    expect(hashFor({ view: 'takes', take: null, device: ID })).toBe('#/');
    expect(hashFor({ view: 'hardware', take: 'x', device: ID })).toBe('#/hardware');
    expect(hashFor({ view: 'new', take: null, device: ID })).toBe('#/new');
    for (const bad of ['#/on/../take/x', '#/on/studio-pc/take/x/vlog/run', `#/on/${ID}/settings/ai`, `#/on/${ID}`]) expect(parseHash(bad)).toEqual({ view: 'takes', take: null, profile: 'talking-head' });
  });
});

describe('the client of another device', () => {
  beforeEach(() => { app.mesh.devices = [device()]; app.route = parseHash(`#/on/${ID}/take/trip/vlog/run`); });
  it('asks everything at the device’s own address, and the shell keeps asking this one', () => {
    expect(new URL(app.client.media('trip', 'vlog', 'master')).pathname).toBe(`/mesh/${ID}/media/trip/vlog/master`);
    expect(new URL(app.client.eventsUrl('trip', 'vlog')).pathname).toBe(`/mesh/${ID}/api/events/trip`);
    expect(new URL(app.here.media('trip', 'vlog', 'master')).pathname).toBe('/media/trip/vlog/master');
    expect(app.client).toBe(app.clientOf(ID));
  });
  it('can do what that device said, and nothing when it is not known', () => {
    expect([app.caps.upload, app.caps.open_folder]).toEqual([true, false]);
    app.mesh.devices = [];
    expect(app.caps.upload).toBe(false);
  });
  it('keeps what waits apart from a project with the same name here', () => {
    keepWaiting('trip', 'vlog', { queue: [{ text: 'there', mode: 'change' } as never], undecided: null }, ID);
    expect(readWaiting('trip', 'vlog').queue).toEqual([]);
    expect(readWaiting('trip', 'vlog', ID).queue).toHaveLength(1);
  });
});

describe('what can be changed', () => {
  const stop = (o: Partial<MeshDevice>) => { const m = new Mesh(); m.devices = [device(o)]; return m.stop(ID); };
  it('everything on this device and on one that is ready', () => {
    expect(new Mesh().stop('')).toBeNull();
    expect(stop({})).toBeNull();
    expect(stop({ state: 'checking' })).toBeNull();
  });
  it.each([
    [{ state: 'offline' }, 'Offline', undefined], [{ state: 'closed', level: 'full' }, 'Closed there', undefined],
    [{ state: 'not_allowed', level: 'none' }, 'Not allowed', undefined], [{ state: 'not_shared' }, 'Not shared', undefined],
    [{ state: 'bad_answer' }, 'No clear answer', undefined],
    [{ level: 'look', version: '0.5.0', update: 'this computer' }, 'Look only', true],
  ] as const)('%o says why', (o, short, look) => {
    const s = stop(o as Partial<MeshDevice>)!;
    expect(s.short).toBe(short);
    expect(s.look).toBe(look);
    expect(s.text).toContain('Edit suite');
  });
  it('names the device to update', () => {
    expect(stop({ level: 'look', update: 'this computer' })!.text).toContain('Update Rushes on this device.');
    expect(stop({ level: 'look', update: 'the other device' })!.text).toContain('Update Rushes on Edit suite.');
  });
  it('a device that left the mesh takes no change', async () => {
    const m = new Mesh();
    await m.refresh({ mesh: vi.fn().mockResolvedValue({ devices: [], ask: [] }) } as never);
    expect(m.stop(ID)!.short).toBe('Not paired');
  });
});

it('AI services are off unless both owners say the device is their own', () => {
  expect(hostedText(device())).toBeNull();
  expect(hostedText(device({ own: false }))).toContain('AI services stay off');
  expect(hostedText(device({ hosted_ai: false }))).toContain('AI services stay off');
});

it('a list that could not be read leaves the devices as they were', async () => {
  const m = new Mesh();
  await m.refresh({ mesh: vi.fn().mockResolvedValue({ devices: [device()], ask: [], opened: true }) } as never);
  await m.refresh({ mesh: vi.fn().mockRejectedValue(new Error('away')) } as never);
  expect(m.pool([take('mine')]).map((h) => [h.t.take, h.on?.name ?? 'here'])).toEqual([['mine', 'here'], ['trip', 'Edit suite']]);
});
