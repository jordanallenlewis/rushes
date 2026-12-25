import type { Client } from './api';

/** Installs every first choice this computer can run and waits for the end. ``null``: the page closed meanwhile. */
export async function installTools(client: Client, closed: () => boolean): Promise<{ ok: boolean; text: string; reason: string } | null> {
  let job = await client.installBest();
  while (!closed() && (job.state === 'running' || job.state === 'paused')) {
    job = await client.runInfo(job.run_id);
    if (job.state === 'running' || job.state === 'paused') await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  if (closed()) return null;
  if (job.state === 'done') return { ok: true, text: 'Installation complete.', reason: '' };
  return {
    ok: false,
    text: 'The installation did not finish. Check the internet connection and the free space on the disk, then try again.',
    reason: job.envelope?.error?.message || job.stderr_tail?.trim().split('\n').at(-1) || '',
  };
}
