// Delete projects to the trash with an Undo toast, and restore them (#257). Used by the project list and the studio.
import { app } from './app.svelte';
import { deletedText, removedText } from './projects';
import type { DeleteResult } from './types';

export interface DeleteTarget {
  take: string;
  name?: string;
  profiles: string[];
}
/** One edit of a project the delete dialog lists. */
export interface DeleteItem {
  take: string;
  profile: string;
  name: string;
  running?: boolean;
}

/** One delete per take, in the order the takes first appear. */
export function groupTargets(items: DeleteItem[]): DeleteTarget[] {
  const by = new Map<string, DeleteTarget>();
  for (const { take, name, profile } of items) {
    const target = by.get(take) ?? { take, name, profiles: [] };
    target.profiles.push(profile);
    by.set(take, target);
  }
  return [...by.values()];
}

/** Delete each target's projects (one call per take); toasts the outcome, with Undo where a trash keeps them. The results that went through. */
export async function deleteProjects(targets: DeleteTarget[], after: () => void = () => undefined, hide = false): Promise<DeleteResult[]> {
  const done: DeleteResult[] = [];
  const names: string[] = [];
  for (const t of targets) {
    if (!t.profiles.length) continue;
    try {
      const result = await app.client.deleteProjects(t.take, t.profiles, hide ? { hide: true } : {});
      done.push(result);
      if (result.projects.length) names.push(t.name ?? result.projects[0].name);
    } catch (e) {
      app.error(e, `Could not delete ${t.take}`);
    }
  }
  if (names.length) app.toast('ok', deletedText(names), undefined, done.some((d) => !d.permanent) ? { label: 'Undo', run: () => void restoreProjects(done, after) } : undefined);
  after();
  return done;
}

export async function restoreProjects(results: DeleteResult[], after: () => void = () => undefined): Promise<void> {
  const restored = new Set<string>();
  for (const d of results) {
    if (d.hidden) await app.client.hideTake(d.take, false).catch((e) => app.error(e, `Could not bring ${d.take} back to the list`));
    for (const p of d.projects) {
      if (!p.trash_id) continue;
      try {
        await app.client.restore(d.take, p.trash_id);
        restored.add(d.take);
      } catch (e) {
        app.error(e, `Could not restore ${p.name}`);
      }
    }
  }
  const n = restored.size;
  if (n) app.toast('ok', n === 1 ? 'Restored the project' : `Restored ${n} projects`);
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
