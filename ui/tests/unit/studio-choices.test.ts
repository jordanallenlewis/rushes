import { afterEach, expect, it, vi } from 'vitest';
import { Client } from '../../src/lib/api';

const draft = { answers: { name: 'wide' }, set: {} };
const deviceKey = 'rushes.stageDevices';
const profileKey = 'rushes.profiles.made';
afterEach(() => {
  localStorage.clear();
  vi.resetModules();
});

async function launch(client: Client) {
  vi.resetModules();
  const { stageDevices } = await import('../../src/lib/stageDevices.svelte');
  const { profileStore } = await import('../../src/lib/profiles.svelte');
  await Promise.all([stageDevices.connect(client), profileStore.connect(client)]);
  return { stageDevices, profileStore };
}

it('moves both legacy stores once and keeps subsequent changes on another port', async () => {
  const data: Record<string, Record<string, unknown>> = { devices: {}, profiles: {} };
  const client = new Client({ base: location.href });
  vi.spyOn(client, 'post').mockImplementation(async (path, body: any) => {
    expect(path).toBe('api/studio/choices');
    return Object.assign(data[body.store], body.values);
  });
  localStorage.setItem(deviceKey, JSON.stringify({ take: { render: 'gpu' } }));
  localStorage.setItem(profileKey, JSON.stringify({ wide: draft }));
  const first = await launch(client);
  expect(localStorage.getItem(deviceKey)).toBeNull();
  expect(localStorage.getItem(profileKey)).toBeNull();
  first.stageDevices.set('take', 'skin', 'cpu');
  first.profileStore.saved('new:1', 'other', draft);
  await vi.waitFor(() => expect(data.profiles.other).toEqual(draft));
  localStorage.clear();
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
