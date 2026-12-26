import { untrack } from 'svelte';
import { app } from './app.svelte';

/** Run this when the server answers again after it was away: the page promised to go on by itself. Called while a
 * component is set up; what somebody has typed or voted stays, so only what could not be read is read again. */
export function whenBack(run: () => void): void {
  let seen = app.back;
  $effect(() => {
    if (app.back === seen) return;
    seen = app.back;
    untrack(run);
  });
}
