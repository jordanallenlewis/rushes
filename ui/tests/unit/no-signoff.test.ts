import { afterEach, expect, it, vi } from 'vitest';
import { app } from '../../src/lib/app.svelte';
import { Session } from '../../src/lib/session.svelte';

afterEach(() => { vi.restoreAllMocks(); app.capsLoaded = false; app.caps.signoff = false; });

async function refreshed(loaded: boolean, signoff: boolean) {
  app.capsLoaded = loaded;
  app.caps.signoff = signoff;
  const run = { run_id: 'r1', take: 'demo', profile: 'vlog', state: 'running' };
  vi.spyOn(app.client, 'runs').mockResolvedValue([run] as never);
  vi.spyOn(app.client, 'status').mockResolvedValue({ stages: { cut: { status: 'fresh' } } } as never);
  const ask = vi.spyOn(app.client, 'signoff').mockRejectedValue(new Error('none here'));
  const s = new Session('demo', 'vlog');
  for (let i = 0; i < 3; i++) await s.refreshRun();
  return { s, ask };
}

it('reads the status of a run on a server without sign-off, and does not ask for one', async () => {
  const { s, ask } = await refreshed(true, false);
  expect(ask).not.toHaveBeenCalled();
  expect(s.status).toMatchObject({ stages: { cut: { status: 'fresh' } } });
});

it('asks where there is sign-off, and before the server has said', async () => {
  expect((await refreshed(true, true)).ask).toHaveBeenCalled();
  vi.restoreAllMocks();
  expect((await refreshed(false, false)).ask).toHaveBeenCalled();
});
