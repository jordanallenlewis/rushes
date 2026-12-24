// Footage dropped on the project list or on the first-run sheet: held here until the new project has its folder,
// then the New project screen uploads it.
import { app } from './app.svelte';
import { suggestTakeName } from './home';

let held: File[] = [];

export const dropped = {
  put(files: File[]): void { held = files; },
  /** The files, once: whoever takes them uploads them. */
  take(): File[] {
    const files = held;
    held = [];
    return files;
  },
};

/** Start a project from files: make its folder under today's name and go on to the upload; a taken name is asked for. */
export async function projectFromFiles(files: File[]): Promise<void> {
  if (!files.length || !app.hereCaps.new_take) return;
  dropped.put(files);
  try {
    const made = await app.here.newTake(suggestTakeName(), false);
    app.go({ view: 'new', take: made.take, device: undefined });
  } catch {
    app.go({ view: 'new', take: null, device: undefined });
  }
}
