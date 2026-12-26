// The autonomy dial: how much the run stops for the person. Every level maps to existing CLI flags, so the UI adds
// no capability the CLI lacks:
//   hands-off  -> rushes run --no-signoff            (never stops; the agent's choices are still all visible)
//   guided     -> rushes run                         (the profile decides; the default)
//   hands-on   -> run body `signoff: true` = rushes run --set review.signoff=true (holds the render until cut, look
//                 and package are signed; review.signoff is a gate key, so serve takes it as its own field, not in set)
// With `capabilities.storyboard_approval` it also says who approves the storyboard before anything heavy starts
// (`storyboard: ask | auto`, review.storyboard): the profile when hands-off, else the person.
// Per-gate overrides (sign a group automatically) are kept here for the R4/R6 auto-sign endpoint; until it exists
// they are shown as coming soon.
import { readPref, writePref } from './prefs';
import { app } from './app.svelte';
import { waitsForBoard, waitsForSignoff } from './runState';
import type { RunView } from './runModel';
import type { CopilotLevel, RunRequest, TakeRun } from './types';

export type Autonomy = 'hands-off' | 'guided' | 'hands-on';

const KEY = 'rushes.autonomy';
const OWN = 'rushes.autonomy.profiles';
const LEVELS: Autonomy[] = ['hands-off', 'guided', 'hands-on'];
const known = (v: unknown): v is Autonomy => LEVELS.includes(v as Autonomy);
/** What the person chose for a profile that names a level of its own (review.level), and which level that was. */
type Chosen = Record<string, { instead: Autonomy; level: Autonomy }>;
function chosenBefore(): Chosen {
  try { return (JSON.parse(readPref(OWN) || '{}') as Chosen | null) ?? {}; } catch { return {}; }
}

/** The level in force: what the person chose with this profile, else what the profile starts with, else the last choice. */
export class AutonomyState {
  /** The profile of the page that is open. */
  profile = $state('');
  // Only an explicit choice is stored (set below), so users who never picked a level get the guided default.
  private last = $state<Autonomy | null>(known(readPref(KEY)) ? (readPref(KEY) as Autonomy) : null);
  private starts = $state<Record<string, Autonomy>>({});
  private chosen = $state<Chosen>(chosenBefore());
  private asked: Promise<void> | null = null;

  of(profile: string): Autonomy {
    const start = this.starts[profile];
    const own = this.chosen[profile];
    if (start && own?.instead === start && known(own.level)) return own.level;
    return start ?? this.last ?? 'guided';
  }
  readonly level: Autonomy = $derived(this.of(this.profile));
  /** The person's own last level, where the open profile asks less than that and nobody has said anything yet. */
  readonly lowered: Autonomy | null = $derived.by(() => {
    const mine = this.last ?? 'guided';
    const start = this.starts[this.profile];
    return start && this.chosen[this.profile]?.instead !== start && LEVELS.indexOf(start) < LEVELS.indexOf(mine) ? mine : null;
  });
  set(v: Autonomy) {
    this.last = v;
    writePref(KEY, v);
    const start = this.starts[this.profile];
    if (start) this.choose(this.profile, start, v);
  }
  private choose(profile: string, instead: Autonomy, level: Autonomy): void {
    this.chosen = { ...this.chosen, [profile]: { instead, level } };
    writePref(OWN, JSON.stringify(this.chosen));
  }
  know(rows: { name: string; level?: string }[]): void {
    this.starts = Object.fromEntries(rows.flatMap((r) => (known(r.level) ? [[r.name, r.level]] : [])));
  }
  /** The person changed what the profile says: nothing to be told about, it is their choice too. */
  startsWith(profile: string, level: string): void {
    this.know([...Object.entries(this.starts).filter(([name]) => name !== profile).map(([name, l]) => ({ name, level: l })), { name: profile, level }]);
    if (known(level)) this.choose(profile, level, level);
  }
  /** Asks the server once which profiles name a level. A run waits for it, so that none starts with less than its profile says. */
  ready(client: { profiles(): Promise<{ name: string; level?: string }[]> }): Promise<void> {
    return (this.asked ??= client.profiles().then((rows) => this.know(rows)).catch(() => { this.asked = null; }));
  }
}
export const autonomy = new AutonomyState();

/** `canSignoff`: the serve advertises `capabilities.signoff`; without it hands-on runs as guided (an older serve
 * would ignore the field or refuse it). */
export function runRequestFor(profile: string, level: Autonomy = autonomy.level, canSignoff = true, copilot: CopilotLevel = 'off', canApprove = false): RunRequest {
  const request: RunRequest = { profile, ...(copilot === 'off' ? {} : { copilot }), ...(canApprove ? { storyboard: level === 'hands-off' ? 'auto' : 'ask' } : {}) };
  if (level === 'hands-off') return { ...request, no_signoff: true };
  if (level === 'hands-on' && canSignoff) return { ...request, signoff: true };
  return request;
}

/** A held build keeps its own sign-offs. Older servers report the hold without the run's settings. */
export function projectRun(profile: string, row: TakeRun | undefined, options: {
  run?: RunView; held?: boolean; copilot?: CopilotLevel; board?: boolean;
}): RunRequest | null {
  const { run, held, copilot, board } = options;
  const error = run?.failed ? run.stages[run.failed]?.error : null;
  const gates = [run?.waitsFor?.waits_for, row?.waits_for, row?.ready];
  const sign = held || gates.includes('signoff') || [run?.endError, error].some(waitsForSignoff);
  const storyboard = gates.includes('storyboard') || [run?.endError, error].some(waitsForBoard);
  const required = sign || (storyboard && row?.signoff !== false) || (row?.status !== 'done' && row?.signoff);
  if (required && !app.caps.signoff) {
    app.toast('info', 'Rushes could not check the remaining sign-offs, so the run did not start.');
    return null;
  }
  return runRequestFor(profile, required ? 'hands-on' : autonomy.of(profile), app.caps.signoff, copilot, board);
}
