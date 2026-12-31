// Delete projects to the trash with an Undo toast, and restore them (#257). Used by the project list and the studio.
import { app } from './app.svelte';
import { bringKept, dropKept } from './kept';
import { deletedText, removedText } from './projects';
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

/** Delete each target's projects (one call per take); toasts the outcome, with Undo where a trash keeps them. The results that went through. */
export async function deleteProjects(targets: DeleteTarget[], after: () => void = () => undefined, hide = false): Promise<DeleteResult[]> {
  const done: DeleteResult[] = [];
  for (const t of targets) {
    if (!t.profiles.length) continue;
    try {
      done.push(await app.client.deleteProjects(t.take, t.profiles, hide ? { hide: true } : {}));
      for (const p of t.profiles) dropKept(t.take, p);
    } catch (e) {
      app.error(e, `Could not delete ${t.take}`);
    }
  }
  const names = done.flatMap((d) => d.projects.length ? [(d.projects.find((p) => p.name !== d.take) ?? d.projects[0]).name] : []);
  if (names.length) app.toast('ok', deletedText(names), undefined, done.some((d) => !d.permanent) ? { label: 'Undo', run: () => void restoreProjects(done, after) } : undefined);
  after();
  return done;
}

export async function restoreProjects(results: DeleteResult[], after: () => void = () => undefined): Promise<void> {
  const back = new Set<string>();
  for (const d of results) {
    if (d.hidden) await app.client.hideTake(d.take, false).catch((e) => app.error(e, `Could not bring ${d.take} back to the list`));
    for (const p of d.projects) {
      if (!p.trash_id) continue;
      try {
        await app.client.restore(d.take, p.trash_id);
        bringKept(d.take, p.profile);
        back.add(d.take);
      } catch (e) {
        app.error(e, `Could not restore ${p.name}`);
      }
    }
  }
  if (back.size) app.toast('ok', back.size === 1 ? 'Restored the project' : `Restored ${back.size} projects`);
  after();
}

/** Remove a take's card from the project list, or bring it back. Footage and runs stay as they are; Undo reverses it. */
export async function hideTake(take: string, name: string, hidden: boolean, after: () => void = () => undefined): Promise<void> {
  try {
    await app.client.hideTake(take, hidden);
  } catch (e) {
    app.error(e, hidden ? `Could not remove ${name} from the list` : `Could not bring ${name} back`);
    return;
  }
  if (hidden) app.toast('ok', removedText(name), undefined, { label: 'Undo', run: () => void hideTake(take, name, false, after) });
  else app.toast('ok', `${name} is back in the list`);
  after();
}
