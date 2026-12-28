import { afterEach, expect, it, vi } from 'vitest';
import { Client } from '../../src/lib/api';

const draft = { answers: { name: 'wide' }, set: {} };
const deviceKey = 'rushes.stageDevices';
const profileKey = 'rushes.profiles.made';
afterEach(() => {
  localStorage.clear();
  vi.resetModules();
});

async function openPage() {
  vi.resetModules();
  const { stageDevices } = await import('../../src/lib/stageDevices.svelte');
  const { profileStore } = await import('../../src/lib/profiles.svelte');
  const connect = (client: Client) => Promise.all([stageDevices.connect(client), profileStore.connect(client)]);
  return { stageDevices, profileStore, connect };
}

async function launch(client: Client) {
  const page = await openPage();
  await page.connect(client);
  return page;
}

function server() {
  const data: Record<string, Record<string, unknown>> = { devices: {}, profiles: {} };
  const client = new Client({ base: location.href });
  const state = { client, data, startup: Promise.resolve(), fail: false, writes: 0 };
  vi.spyOn(client, 'post').mockImplementation(async (path, body: any) => {
    expect(path).toBe('api/studio/choices');
    const { store, values, migrate } = body;
    if (migrate) await state.startup;
    else {
      state.writes++;
      if (state.fail) throw new Error('offline');
    }
    data[store] = migrate ? { ...values, ...data[store] } : { ...data[store], ...values };
    return data[store];
  });
  return state;
}

it.each([
  ['null', {}],
  ['{', {}],
  [JSON.stringify({ wide: draft }), { wide: draft }],
])('opens with profile storage %s', async (raw, expected) => {
  localStorage.setItem(profileKey, raw);
  sessionStorage.setItem('rushes.profiles.edits', raw);
  sessionStorage.setItem('rushes.profiles.fresh', raw);
  const { profileStore } = await openPage();
  expect(profileStore.made).toEqual(expected);
  expect(profileStore.edits).toEqual(expected);
  expect(profileStore.fresh).toEqual(expected);
});

it('keeps changes made while startup is waiting, including Auto and a new profile', async () => {
  const s = server();
  s.data.devices.take = { render: 'gpu', matte: 'gpu', copilot: 'advise' };
  s.data.profiles.old = draft;
  let resume!: () => void;
  s.startup = new Promise((resolve) => { resume = resolve; });
  const page = await openPage();
  const ready = page.connect(s.client);
  page.stageDevices.set('take', 'render', 'cpu');
  page.stageDevices.set('take', 'matte', 'auto');
  page.profileStore.saved('new:1', 'wide', draft);
  resume();
  await ready;
  expect(page.stageDevices.chosen.take).toEqual({ render: 'cpu', copilot: 'advise' });
  expect(page.profileStore.made).toEqual({ old: draft, wide: draft });
  expect(s.data).toEqual({ devices: page.stageDevices.chosen, profiles: page.profileStore.made });
});

it('retries failed saves until accepted without replaying stale browser choices', async () => {
  const s = server();
  s.data.devices = { take: { render: 'gpu' }, other: { skin: 'gpu' } };
  s.data.profiles.wide = { answers: {}, set: {} };
  const first = await launch(s.client);
  s.fail = true;
  first.stageDevices.set('take', 'render', 'auto');
  first.profileStore.saved('wide', 'wide', draft);
  await vi.waitFor(() => expect(s.writes).toBe(2));
  s.data.devices.other = { skin: 'cpu' };
  const offline = await launch(s.client);
  expect(s.writes).toBe(4);
  expect(offline.stageDevices.chosen.take).toEqual({});
  expect(offline.profileStore.made.wide).toEqual(draft);
  s.fail = false;
  const next = await launch(s.client);
  expect(next.stageDevices.chosen).toEqual({ take: {}, other: { skin: 'cpu' } });
  expect(next.profileStore.made.wide).toEqual(draft);
  expect(s.data).toEqual({ devices: next.stageDevices.chosen, profiles: next.profileStore.made });
  s.data.devices.take = { render: 'gpu' };
  expect((await launch(s.client)).stageDevices.get('take', 'render')).toBe('gpu');
});

it('moves both legacy stores once and keeps subsequent changes on another port', async () => {
  const { client, data } = server();
  localStorage.setItem(deviceKey, JSON.stringify({ take: { render: 'gpu' } }));
  localStorage.setItem(profileKey, JSON.stringify({ wide: draft }));
  const first = await launch(client);
  expect(localStorage.getItem(deviceKey)).toBeNull();
  expect(localStorage.getItem(profileKey)).toBeNull();
  first.stageDevices.set('take', 'skin', 'cpu');
  first.profileStore.saved('new:1', 'other', draft);
  await vi.waitFor(() => expect(data.profiles.other).toEqual(draft));
  localStorage.clear();
  localStorage.setItem(deviceKey, JSON.stringify({ take: { render: 'cpu' } }));
  const next = await launch(client);
  expect(next.stageDevices.chosen.take).toEqual({ render: 'gpu', skin: 'cpu' });
  expect(next.profileStore.made).toEqual({ wide: draft, other: draft });
});

it('keeps both stores on the same port with an older serve', async () => {
  const client = new Client({ base: location.href });
  vi.spyOn(client, 'post').mockRejectedValue(new Error('404'));
  const first = await launch(client);
  first.stageDevices.set('take', 'render', 'cpu');
  first.profileStore.saved('new:1', 'wide', draft);
  const next = await launch(client);
  expect(next.stageDevices.get('take', 'render')).toBe('cpu');
  expect(next.profileStore.made.wide).toEqual(draft);
});
