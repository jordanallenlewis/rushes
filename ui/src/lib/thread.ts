// The take's steering thread (#40): say a change in plain words, Rushes applies it as a normal edit (feedback.json,
// then feedback apply) and records both sides in <take>/thread.json, so the thread is the same after a reload and a
// `rushes serve` restart. The run that follows takes the person's autonomy choice as it is (runRequestFor): a message
// never signs off and never turns sign-off off; only hands-off, chosen by the person, renders without it.
import { stepInSentence } from './stepNames';
import type { RunRequest, ThreadMessage } from './types';

export interface ThreadSay {
  mode?: 'ask' | 'change' | 'undo' | 'accept' | 'leave';
  undo?: string;
  /** With accept or leave: the answer whose suggestion is meant. */
  offer?: string;
  words?: string;
  profile: string;
  text: string;
  /** The playhead, output seconds: what "this" is when nothing is selected. */
  at?: number;
  /** The selected decision id: what "this" is. */
  id?: string;
  propose?: boolean;
  signoff?: true;
  no_signoff?: true;
  /** While a run works, that run picks the change up. */
  during?: boolean;
  /** false: apply only, start no run. */
  run?: boolean;
}

/** The POST body: the message and, from the run request the autonomy dial gives, only who signs off. */
export function sayBody(text: string, at: number | null, selected: string | null, run: RunRequest): ThreadSay {
  const body: ThreadSay = { profile: run.profile ?? 'talking-head', text: text.trim() };
  if (selected) body.id = selected;
  else if (at != null && Number.isFinite(at) && at >= 0) body.at = Math.round(at * 1000) / 1000;
  if (run.signoff === true) body.signoff = true;
  if (run.no_signoff === true) body.no_signoff = true;
  return body;
}

/** The word under an answer: what happened to the message. */
export function statusWord(m: ThreadMessage): string {
  if (m.status === 'applied') return m.rerun_from ? `Applied · re-runs from ${stepInSentence(m.rerun_from)}` : 'Applied';
  if (m.status === 'noted') return 'Not applied · kept as a note';
  if (m.status === 'unchanged') return 'Already so';
  return '';
}

/** Messages after a new pair, without a duplicate when the list was reloaded meanwhile. */
export function appendPair(list: ThreadMessage[], mine: ThreadMessage | null, reply: ThreadMessage): ThreadMessage[] {
  const seen = new Set(list.map((m) => m.id));
  return [...list.map((m) => (m.id === reply.id ? reply : m)), ...[mine, reply].flatMap((m) => (m && !seen.has(m.id) ? [m] : []))];
}
