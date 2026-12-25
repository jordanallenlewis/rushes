// The way to the storyboard a run waits for: it opens, and where none was made yet its making starts on the way.
import { app } from './app.svelte';

export async function openBoard(take: string, profile: string, make: boolean): Promise<void> {
  if (make) {
    try { await app.client.storyboardMake(take, profile); } catch (e) { app.error(e, 'Could not start the storyboard'); }
  }
  app.go({ view: 'storyboard', take, profile });
}
