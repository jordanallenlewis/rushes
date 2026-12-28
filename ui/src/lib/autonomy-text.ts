import type { Autonomy } from './autonomy.svelte';
export const STOPS = ['cut', 'look', 'package'] as const;
export type Stop = (typeof STOPS)[number];
const NAMES: Record<Autonomy, string> = { 'hands-off': 'Hands-off', guided: 'Guided', 'hands-on': 'Hands-on' };
/** A profile that asks less than the person usually wants says so, and never quietly. */
export const startsLower = (level: Autonomy, mine: Autonomy): string => `This profile starts ${NAMES[level].toLowerCase()}. You usually work ${NAMES[mine].toLowerCase()}.`;
export function describeAutonomy(level: Autonomy, profilePauses: boolean | null): { stops: Stop[]; text: string } {
  if (level === 'hands-off') return { stops: [], text: 'Never pauses: runs straight through to the render.' };
  if (level === 'hands-on') return { stops: [...STOPS], text: 'Pauses after the cut for you to sign it off, and before the final video for look and package.' };
  if (profilePauses === true) return { stops: [...STOPS], text: 'Your profile pauses for cut, look and package.' };
  if (profilePauses === false) return { stops: [], text: "Your profile doesn't pause, so this runs straight through." };
  return { stops: [], text: 'Your profile decides where it pauses.' };
}
