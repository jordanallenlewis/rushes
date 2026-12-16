// Delete projects to the trash with an Undo toast, and restore them (#257). Used by the project list and the studio.
import { app } from './app.svelte';
import { deletedText } from './projects';
import type { DeleteResult } from './types';

export interface DeleteTarget {
  take: string;
  profiles: string[];
}
/** One project the delete dialog lists. */
export interface DeleteItem {
  take: string;
  profile: string;
  name: string;
  running?: boolean;
}

/** One delete per take, in the order the takes first appear. */
export function groupTargets(items: DeleteItem[]): DeleteTarget[] {
  const by = new Map<string, string[]>();
  for (const i of items) by.set(i.take, [...(by.get(i.take) ?? []), i.profile]);
  return [...by].map(([take, profiles]) => ({ take, profiles }));
}

/** Delete each target's projects (one call per take); toasts the outcome with Undo. The results that went through. */
export async function deleteProjects(targets: DeleteTarget[], after: () => void = () => undefined): Promise<DeleteResult[]> {
  const done: DeleteResult[] = [];
  for (const t of targets) {
    if (!t.profiles.length) continue;
    try {
      done.push(await app.client.deleteProjects(t.take, t.profiles));
    } catch (e) {
      app.error(e, `Could not delete ${t.take}`);
    }
  }
  const names = done.flatMap((d) => d.projects.map((p) => p.name));
  if (names.length) app.toast('ok', deletedText(names), undefined, { label: 'Undo', run: () => void restoreProjects(done, after) });
  after();
  return done;
}

export async function restoreProjects(results: DeleteResult[], after: () => void = () => undefined): Promise<void> {
  let n = 0;
  for (const d of results)
    for (const p of d.projects) {
      if (!p.trash_id) continue;
      try {
        await app.client.restore(d.take, p.trash_id);
        n++;
      } catch (e) {
        app.error(e, `Could not restore ${p.name}`);
      }
    }
  if (n) app.toast('ok', n === 1 ? 'Restored the project' : `Restored ${n} projects`);
  after();
}
