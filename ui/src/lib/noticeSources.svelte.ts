// What the studio already knows and says by itself. The rules are in updateModel.ts.
import { updates } from './updates.svelte';

/** Start everything; call it inside a component, it uses effects. */
export function watchHappenings(): void {
  $effect(() => updates.start());
  $effect(() => updates.tell());
}
