// Project names (#256) and deletes (#257). A project is a run folder of a take (`_rushes/<profile>`); its name is the
// name the user gave it, else the title Rushes chose for the finished video, else its recording's name, else the
// take's name (untitled).
import type { RunRow } from './runs';
import type { Take, TrashEntry } from './types';
import { fmtBytes } from './home';

export interface ProjectName {
  name: string;
  /** No title yet: the take's name stands in. */
  untitled: boolean;
  source: 'manual' | 'title' | 'file' | 'take';
}

/** The display name of a run (an older serve sends no name: the take's name, untitled). */
export function projectName(take: string, run?: Pick<RunRow, 'name' | 'name_source'> | null, before?: Pick<Take, 'name' | 'name_source'> | null): ProjectName {
  const said = run?.name && run.name_source !== 'take' ? run : before; // before a run it is the project's own
  const name = said?.name?.trim();
  const source = said?.name_source ?? 'take';
  if (!name || source === 'take') return { name: take, untitled: true, source: 'take' };
  return { name, untitled: false, source };
}

/** The name people see for a whole take: the one somebody gave a run of it or its video's title, else the take's own. */
export function takeName(t: Pick<Take, 'take' | 'runs' | 'name' | 'name_source'>): string {
  return projectName(t.take, (t.runs?.find((r) => r.name_source && r.name_source !== 'take') ?? t.runs?.[0]) as RunRow | undefined, t).name;
}

/** The browser tab's title for a view. */
export function tabTitle(name?: string | null): string {
  return name ? `${name} · Rushes` : 'Projects · Rushes';
}

/** Split what a delete dialog lists into what goes and what is held back: a delete is per take and all or nothing,
 *  so a take with any run still running keeps every one of its projects (the server refuses such a take as well). */
export function splitDelete<T extends { take: string; running?: boolean }>(items: T[]): { go: T[]; held: T[] } {
  const busy = new Set(items.filter((i) => i.running).map((i) => i.take));
  return { go: items.filter((i) => !busy.has(i.take)), held: items.filter((i) => busy.has(i.take)) };
}

/** "Frees 1.2 GB" for the confirm dialog; null while the size is not known. */
export function freesText(bytes: number | null | undefined): string | null {
  return typeof bytes === 'number' ? `Frees ${fmtBytes(bytes)}` : null;
}

/** "Deleted 2 projects" / "Deleted How I run agents at home". */
export function deletedText(names: string[]): string {
  return names.length === 1 ? `Deleted ${names[0]}` : `Deleted ${names.length} projects`;
}

/** "in 6 days" / "today" until a trashed project is removed for good. */
export function expiresText(e: Pick<TrashEntry, 'expires'>, now = Date.now() / 1000): string {
  const days = Math.floor((e.expires - now) / 86400);
  if (days < 1) return 'removed today';
  return `removed in ${days} day${days === 1 ? '' : 's'}`;
}

/** The takes the project list shows: the hidden ones only under the Hidden filter, which shows nothing else (#268). */
export function visibleTakes<T extends { hidden?: boolean }>(takes: T[], showHidden: boolean): T[] {
  return takes.filter((t) => !!t.hidden === showHidden);
}

/** "Removed Team demo from the list" / "Removed 2 projects from the list". */
export function removedText(name: string): string {
  return `Removed ${name} from the list`;
}
