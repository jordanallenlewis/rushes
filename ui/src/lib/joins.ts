// How one picture gives way to the next (the review pack's transitions), in words and as choices.
import type { JoinKind, JoinStyle, TransitionEntry } from './types';

export const JOIN_LOOK: Record<JoinStyle, string> = { none: 'Straight cut', dissolve: 'Dissolve', dip: 'Dip to black', whip: 'Whip', zoom: 'Zoom', slide: 'Slide', material: 'Matched blend' };
const PLAIN: JoinStyle[] = ['none', 'dissolve'];
const CLIP: JoinStyle[] = ['none', 'dissolve', 'dip', 'whip', 'zoom', 'slide'];

/** The looks the render can draw at a join; the one it has now is always among them. */
export function looks(t: Pick<TransitionEntry, 'join' | 'style'>): JoinStyle[] {
  const can = t.join.startsWith('broll') ? CLIP : PLAIN;
  return can.includes(t.style) ? can : [t.style, ...can];
}
/** The picture an answer is about. None while the edit says something newer than the picture: the answer is then about
 * the edit, and the picture that is on its way must not refuse it as changed since. */
export const seenRev = (t: Pick<TransitionEntry, 'rev' | 'asked'>): string => (t.asked ? '' : t.rev);
/** The longest it may last, seconds. */
export const longest = (join: JoinKind): number => (/^(broll|layout)/.test(join) ? 2 : 1);
/** The step that draws it: what a change makes again from. */
export const joinStage = (join: JoinKind): string => (join.startsWith('broll') ? 'broll' : join.startsWith('layout') ? 'layout' : join === 'bumper' ? 'render' : 'moves');

export function joinPlace(t: Pick<TransitionEntry, 'join' | 'insert'>): string {
  const clip = t.insert ? ` ${t.insert.replace(/[-_]+/g, ' ')}` : ' the clip';
  const said: Record<JoinKind, string> = {
    cut: 'between two pieces', chapter: 'into the chapter', broll_in: `into${clip}`, broll_out: `out of${clip}`,
    layout_in: 'to you, full screen', layout_out: 'back to your screen', bumper: 'at the intro and outro',
  };
  return said[t.join];
}
const seconds = (s: number): string => `${Math.round(s * 100) / 100} s`;
export const joinText = (t: Pick<TransitionEntry, 'join' | 'insert' | 'style' | 'duration_s'>): string =>
  `${JOIN_LOOK[t.style]}${t.style !== 'none' && t.duration_s ? `, ${seconds(t.duration_s)}` : ''}, ${joinPlace(t)}`;
