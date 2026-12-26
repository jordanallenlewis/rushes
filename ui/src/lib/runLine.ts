// The one line under a project's toolbar: what is happening, and the one thing to do about it. Pure.
//
// Invariants: every project page gets the same line for the same state. What matters more comes first: a server that is
// gone, then a run that is going or asks for something, then what waits to be made, then how the project stands.
import { headline, type RunView } from './runModel';
import type { NeedsYou, RunSummary } from './runState';
import { readySays, WORDS } from './standing';

export type LineId =
  | 'blank' | 'still' | 'silent' | 'lost' | 'back' | 'starting' | 'running' | 'paused' | 'waiting' | 'unmade' | 'failed' | 'stopped' | 'planning' | 'new-video' | 'pending' | 'changed' | 'ready' | 'new';
export type LineAct = 'again' | 'pause' | 'resume' | 'cancel' | 'sign' | 'change' | 'board' | 'approve' | 'review' | 'build' | 'remedy' | 'retry' | 'why' | 'watch' | 'compare' | 'close' | 'checks';
export interface Act { id: LineAct; label: string; /** the one thing to do */ main?: boolean; /** shorter, on a phone */ short?: string }
export interface Line { id: LineId; tone: 'plain' | 'going' | 'ask' | 'good' | 'bad'; text: string; more: string; acts: Act[]; /** 0 to 1 while something goes on; null: no bar */ bar: number | null }

/** A video that came since somebody looked: from which run, and how many changes are in it that were not before. */
export interface NewVideo { run: string; changes: number; before: boolean }

export interface LineInput {
  /** null while it is there; seconds since it stopped answering */
  lostFor: number | null;
  /** it answers, but not to this page: its address is from before a restart (`link`), or it has a problem (`error`) */
  refuses?: 'link' | 'error' | null;
  /** it has just come back */
  back: boolean;
  /** seconds this page has waited for the first answer about the project; null once it has come */
  waited: number | null;
  summary: RunSummary;
  run: RunView;
  /** from the one clock (pace.ts) */
  progress: number | null;
  time: string;
  canPause: boolean;
  readOnly: boolean;
  /** the storyboard is being made: what it does */
  planning: string | null;
  /** changes that were sent and that the run that ended did not make */
  unmade: number;
  newVideo: NewVideo | null;
  /** the server answers, but the events of the run do not get through */
  mute?: boolean;
  /** Review shows the video from before that one */
  showsBefore?: boolean;
  /** changes that Apply would send now and what they make again */
  pending: number;
  /** Apply was pressed for them already: they follow when this run is over */
  promised?: boolean;
  remakes: string | null;
  /** changes of the edit that the video does not show: what the next run makes; null when there are none */
  behind: string | null;
  /** the plain names of the checks that only warned */
  toCheck: string[];
  /** this page is the storyboard, which has its own approval */
  onBoard: boolean;
  canApprove?: boolean;
}

export const LOST_AFTER = 2;
export const LOST_LONG = 15;
const s = (n: number) => (n === 1 ? '' : 's');
export const changes = (n: number) => `${n} change${s(n)}`;
const line = (id: LineId, tone: Line['tone'], text: string, more = '', acts: Act[] = [], bar: number | null = null): Line => ({ id, tone, text, more, acts, bar });
const lower = (text: string) => (/^[A-Z][a-z]/.test(text) ? text[0].toLowerCase() + text.slice(1) : text);

const ASKS = { cut: ['is the cut right?', 'Chapters, cuts and what was left out.'], look: ['is the look right?', 'Picture, blur, music.'], package: ['is the finish right?', 'Graphics, captions, chapter names.'] } as const;
function waits(n: NeedsYou, i: LineInput): Line {
  const say = (text: string, more: string, acts: Act[]) => line('waiting', 'ask', `${WORDS.waiting}: ${text}`, more, i.readOnly ? [] : acts);
  if (n.next === 'sign' && n.group) {
    const [ask, covers] = ASKS[n.group];
    const about = i.pending ? `${changes(i.pending)} not in it yet.` : covers;
    return say(ask, about, [{ id: 'sign', label: 'Looks right, continue', short: 'Looks right', main: true }, { id: 'change', label: 'Change something', short: 'Change' }]);
  }
  if (n.next === 'review') return say('look at the edit', n.covers, [{ id: 'review', label: 'Review', main: true }]);
  if (n.next === 'build') return say(lower(n.title), n.covers, [{ id: 'build', label: 'Make the video', main: true }]);
  if (i.onBoard) return say(n.board === 'make' ? 'the storyboard comes first' : 'is the storyboard right?', n.board === 'make' ? '' : 'Approve it and the video is made.', []);
  if (n.board === 'make') return say('the storyboard comes first', '', [{ id: 'board', label: 'Make the storyboard', short: 'Make it', main: true }]);
  const acts: Act[] = [{ id: 'board', label: 'Open the storyboard', short: 'Open', main: !i.canApprove }];
  if (i.canApprove) acts.unshift({ id: 'approve', label: 'Review and approve', short: 'Approve…', main: true });
  return say('is the storyboard right?', '', acts);
}

export function lineOf(i: LineInput): Line {
  const { summary: sum, run } = i;
  const bar = i.progress ?? 0;
  if (i.lostFor !== null && i.lostFor >= LOST_AFTER) {
    const going = ['running', 'starting', 'paused'].includes(sum.kind) ? bar : null;
    return i.lostFor >= LOST_LONG
      ? line('lost', 'bad', 'Connection to Rushes lost. Is Rushes still running?', 'What you did is kept in this browser.', [{ id: 'again', label: 'Try again' }], going)
      : line('lost', 'bad', 'Connection to Rushes lost. Trying again…', '', [], going);
  }
  if (i.refuses) {
    const going = ['running', 'starting', 'paused'].includes(sum.kind) ? bar : null;
    return i.refuses === 'link'
      ? line('lost', 'bad', 'This address is no longer valid.', 'Open Rushes again from the app, or with the address it printed. What you did is kept in this browser.', [], going)
      : line('lost', 'bad', 'Rushes had a problem. Trying again…', 'What you did is kept in this browser.', [{ id: 'again', label: 'Try again' }], going);
  }
  if (i.back) return line('back', 'good', 'Connected again');
  if (sum.kind === 'loading' && i.mute) return line('silent', 'bad', 'The progress does not get through.', 'Rushes itself works. Something between it and this page stops it.', [{ id: 'again', label: 'Try again' }]);
  if (sum.kind === 'loading') {
    const waited = i.waited ?? 0;
    return waited >= LOST_LONG ? line('silent', 'bad', 'Rushes does not answer.', 'What you did is kept in this browser.', [{ id: 'again', label: 'Try again' }]) : waited >= 5 ? line('still', 'plain', 'Still loading…') : line('blank', 'plain', '');
  }
  const cancel: Act = { id: 'cancel', label: 'Cancel' };
  if (sum.kind === 'starting' && i.mute) return line('silent', 'bad', 'The progress does not get through.', 'The video is being made all the same.', []);
  if (sum.kind === 'starting') return line('starting', 'going', 'Starting…', i.time, [], bar);
  if (sum.kind === 'running') {
    const more = [i.time, i.pending ? (i.promised ? `${i.pending} more after this run` : `${i.pending} more wait${s(i.pending) ? '' : 's'} for Apply`) : ''].filter(Boolean).join(' · ');
    return line('running', 'going', sum.headline, more, i.canPause ? [{ id: 'pause', label: 'Pause' }] : [cancel], bar);
  }
  if (sum.kind === 'paused') {
    const step = run.current ?? run.order.find((n) => run.stages[n]?.status === 'running');
    return line('paused', 'going', step ? `Paused at “${lower(headline(step, run.cutMode))}”` : WORDS.paused, '', [{ id: 'resume', label: 'Resume', main: true }, cancel], bar);
  }
  if (i.planning) return line('planning', 'going', WORDS.planning, `${i.planning}…`);
  if (sum.kind === 'needs-you' && sum.needsYou) return waits(sum.needsYou, i);
  if (sum.kind === 'failed' && sum.failure) {
    if (i.unmade && !sum.failure.verdict) return line('unmade', 'bad', `Your ${i.unmade === 1 ? 'change is' : 'changes are'} saved. The video was not made.`, sum.failure.title, i.readOnly ? [] : [{ id: 'retry', label: 'Try again', main: true }, { id: 'why', label: 'See why', short: 'Why' }]);
    const fix = i.readOnly || sum.finishing ? null : sum.failure.remedy ? { id: 'remedy' as const, label: sum.failure.remedy.primary.label, short: sum.failure.remedy.primary.label.replace(/^(Re-run)\b.*/, '$1'), main: true } : sum.failure.checks ? null : { id: 'retry' as const, label: 'Try again', main: true };
    return line('failed', 'bad', sum.failure.title, '', [...(fix ? [fix] : []), { id: 'why', label: 'See why', short: 'Why' }]);
  }
  if (sum.kind === 'stopped') return line('stopped', 'plain', sum.headline.replace(/^Stopped · (.*)$/, (_, step: string) => `Stopped at “${lower(step)}”`), 'Finished steps are kept.', i.readOnly ? [] : [{ id: 'resume', label: 'Resume', main: true }]);
  // the run never started, so there is no failure of its own to name
  if (i.unmade) return line('unmade', 'bad', `Your ${i.unmade === 1 ? 'change is' : 'changes are'} saved. The video was not made.`, '', i.readOnly ? [] : [{ id: 'retry', label: 'Try again', main: true }]);
  if (i.newVideo) return line('new-video', 'good', 'New video ready', [i.newVideo.changes ? changes(i.newVideo.changes) : '', i.pending ? `${i.pending} more not in it yet` : ''].filter(Boolean).join(' · '), [{ id: 'watch', label: 'Watch' }, ...(i.newVideo.before ? [{ id: 'compare' as const, ...(i.showsBefore ? { label: 'Show the new video', short: 'Show new' } : { label: 'Compare with before', short: 'Compare' }) }] : []), { id: 'close', label: 'Close' }]);
  if (i.pending) return line('pending', 'plain', `${changes(i.pending)} not in the video yet`, i.remakes ?? '');
  if (sum.kind === 'done') {
    if (i.behind !== null) return line('changed', 'plain', WORDS.changed, `Not in the video yet. ${i.behind}`.trim(), i.readOnly ? [] : [{ id: 'build', label: 'Make the video' }]);
    return line('ready', 'good', `${readySays(i.toCheck)}${i.toCheck.length ? '.' : ''}`, '', i.toCheck.length ? [{ id: 'checks', label: 'Look' }] : []);
  }
  return line('new', 'plain', WORDS.new);
}
