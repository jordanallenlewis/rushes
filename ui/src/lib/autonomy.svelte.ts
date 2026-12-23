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
import type { CopilotLevel, RunRequest } from './types';

export type Autonomy = 'hands-off' | 'guided' | 'hands-on';

const KEY = 'rushes.autonomy';

class AutonomyState {
  level = $state<Autonomy>((readPref(KEY) as Autonomy | null) || 'guided');
  // Only an explicit choice is stored (set below), so users who never picked a level get the guided default.
  set(v: Autonomy) {
    this.level = v;
    writePref(KEY, v);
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
