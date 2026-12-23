import type { Autonomy } from './autonomy.svelte';
import type { RunView } from './runModel';
import type { ThreadMessage } from './types';
import { groupDecisions, type DecisionGroup } from './decisionGroups';
import type { Decided } from './agentModel';

export interface Point { at: number; label?: string; id?: string; part?: string }
export interface Pending { text: string; point: Point | null; mode: 'ask' | 'change' | 'undo'; undo?: string }
/** A question the next message in the box answers, and what to do with the answer. */
export interface Answering { id: string; ask: string; send: (text: string) => void }

export function shouldAsk(level: Autonomy, important: boolean) {
  return level === 'hands-on' || (level === 'guided' && important);
}

export function question(text: string) {
  return /[?？]$|^(why|what|when|where|how|which|who|is|are|did|do you|can you explain|tell me|explain|describe|suggest)\b/i.test(text.trim());
}

export function estimate(run: RunView, previous: Record<string, number>) {
  // A conservative upper estimate. A warm cache can make the actual run shorter.
  const names = new Set([...run.order, ...Object.keys(previous)]);
  return Math.ceil([...names].reduce((s, k) => s + (previous[k] || run.stages[k]?.secs || 0), 0));
}

export function nextTurn(queue: Pending[], active: boolean, sending: boolean) {
  return !active && !sending ? queue[0] : undefined;
}

export function timeline(decisions: Decided[], messages: ThreadMessage[]) {
  const steps = groupDecisions(decisions).map(group => ({
    key: 'step-' + group.id, time: group.items.at(-1)!.t, group,
  }));
  const turns = messages.map(message => ({
    key: message.id, time: Date.parse(message.at) / 1000 || 0, message,
  }));
  return [...steps, ...turns].sort((a, b) => a.time - b.time);
}

/** What one message box does with a message: answer it, make the change, or (a request phrased as a question, "could you
 *  cut the intro?") ask the person once whether to do it or explain it. */
export type Intent = 'ask' | 'change' | 'unsure';
const REQUEST = /^(?:(?:can|could|would|will) (?:you|we)|(?:should|shall) (?:we|i)|(?:what|how) about|what if)\b/i;
const EXPLAIN = /\b(?:explain|tell me|describe|why|what does|what is|what's)\b/i;
export function intent(text: string): Intent {
  const clean = text.trim();
  if (REQUEST.test(clean) && !EXPLAIN.test(clean)) return 'unsure';
  return question(clean) ? 'ask' : 'change';
}

// A decision in the agent's own words: "I kept the second attempt." The recorded choice is an imperative ("Keep the
// second attempt"); only a known verb is put in the past, anything else is quoted as the choice it is.
const IRREGULAR: Record<string, string> = {
  keep: 'kept', cut: 'cut', put: 'put', set: 'set', make: 'made', hold: 'held', leave: 'left', choose: 'chose', take: 'took',
  split: 'split', bring: 'brought', hide: 'hid', speed: 'sped', let: 'let', find: 'found', lay: 'laid', spread: 'spread', write: 'wrote',
};
const VERBS = new Set([...Object.keys(IRREGULAR),
  'use', 'add', 'remove', 'shorten', 'lengthen', 'tighten', 'push', 'pull', 'punch', 'zoom', 'move', 'place', 'blend', 'trim', 'drop',
  'skip', 'mute', 'lower', 'raise', 'open', 'start', 'end', 'swap', 'replace', 'cover', 'soften', 'slow', 'crop', 'frame', 'centre',
  'center', 'follow', 'apply', 'insert', 'fade', 'mix', 'duck', 'boost', 'reduce', 'extend', 'merge', 'join', 'pick', 'show', 'restore',
  'shift', 'snap', 'fix', 'clean', 'balance', 'match', 'level', 'name', 'title', 'caption', 'mark', 'ignore', 'pass']);
export function past(verb: string): string {
  const v = verb.toLowerCase();
  if (IRREGULAR[v]) return IRREGULAR[v];
  if (v.endsWith('e')) return v + 'd';
  if (/[^aeiou]y$/.test(v)) return v.slice(0, -1) + 'ied';
  if (/^[^aeiou]*[aeiou][bdgmnpt]$/.test(v)) return v + v.at(-1) + 'ed';
  return v + 'ed';
}
const sentence = (text: string) => {
  const t = text.trim().replace(/[\s.;,]+$/, '');
  return t ? t[0].toUpperCase() + t.slice(1) + (/[?!]$/.test(t) ? '' : '.') : '';
};
// "1080p" or "B-roll" keep their capital; "Music" in the middle of a sentence does not
const lowerFirst = (text: string) => (/^[A-Z][a-z]/.test(text) ? text[0].toLowerCase() + text.slice(1) : text);

export function spoken(d: Pick<Decided, 'choice' | 'why' | 'rejected'>): { did: string; why: string } {
  let choice = d.choice.trim().replace(/\.$/, '');
  // a zoom amount is a detail: the percentage stays in Details
  choice = choice.replace(/^(push in|pull out|punch in) to (\d+)%/i, (_m, move: string, pct: string) => {
    const by = Math.abs(Number(pct) - 100);
    return `${move} ${by <= 10 ? 'a little' : by >= 20 ? 'a lot' : ''}`.trim();
  });
  const [first, ...rest] = choice.split(/\s+/);
  let did: string;
  if (first && VERBS.has(first.toLowerCase())) did = sentence(`I ${past(first)} ${rest.join(' ')}`);
  else if (/^none( of them)?$/i.test(choice)) did = 'I passed over every option.';
  else {
    const [what, value] = choice.split(/:\s+/, 2);
    did = value ? sentence(`${what}: I chose ${lowerFirst(value)}`) : sentence(`I chose ${lowerFirst(choice)}`);
  }
  let why = d.why.trim();
  if (!why && d.rejected[0]?.why) why = `${d.rejected[0].label}: ${d.rejected[0].why}`;
  // "covers the jump cut" reads as a fragment; "It covers the jump cut" is what a person says
  if (/^\w+s\s+(?:the|a|an|your|its|this|that|every|each|some|one|two)\b/i.test(why) && !/^(?:this|its|his|was|is|has)\b/i.test(why)) why = `it ${why}`;
  return { did, why: sentence(why) };
}

/** Unsure: the agent says so and asks for a look. */
export const unsure = (d: Pick<Decided, 'confidence'>) => d.confidence != null && d.confidence < 0.7;
/** At least this many sure choices of one kind fold into one quiet line. */
export const ROUTINE = 3;
export type DecisionRow =
  | { key: string; time: number; kind: 'decision'; decision: Decided }
  | { key: string; time: number; kind: 'routine'; group: DecisionGroup; items: Decided[] };

/** Every decision as one message, in the order they were made; routine ones of a kind fold into one line. */
export function decisionRows(decisions: Decided[]): DecisionRow[] {
  return groupDecisions(decisions).flatMap((group): DecisionRow[] => {
    const sure = group.items.filter((d) => !unsure(d));
    const fold = sure.length >= ROUTINE;
    return [
      ...(fold ? [{ key: 'routine-' + group.id, time: sure.at(-1)!.t, kind: 'routine' as const, group, items: sure }] : []),
      ...(fold ? group.items.filter(unsure) : group.items).map((decision) => ({ key: 'decision-' + decision.id, time: decision.t, kind: 'decision' as const, decision })),
    ];
  }).sort((a, b) => a.time - b.time);
}

const LINES: Partial<Record<string, (n: number) => string>> = {
  camera: (n) => `Made ${n} camera moves`, softcuts: (n) => `Softened ${n} cuts`, broll: (n) => `Placed ${n} pieces of B-roll`,
  sound: (n) => `Made ${n} sound choices`, layout: (n) => `Placed ${n} cards and graphics`, titles: (n) => `Wrote ${n} titles and texts`,
  skipped: (n) => `Passed over ${n} options`,
};
/** The quiet line of a folded group: "Made 12 camera moves". */
export function routineLine(group: Pick<DecisionGroup, 'id' | 'name'>, count: number): string {
  return LINES[group.id]?.(count) ?? `${group.name}: ${count} choices`;
}

/** Rows from the panel and the thread's messages, oldest first. */
export function merge<T extends { key: string; time: number }>(items: T[], messages: ThreadMessage[]): ({ key: string; time: number } & ({ item: T; message?: never } | { message: ThreadMessage; item?: never }))[] {
  const turns = messages.map((message) => ({ key: message.id, time: Date.parse(message.at) / 1000 || 0, message }));
  return [...items.map((item) => ({ key: item.key, time: item.time, item })), ...turns].sort((a, b) => a.time - b.time);
}

export function plain(text: string) {
  return text.replace(/ The re-run starts at .+$/, '')
    .replace(/\s*\(proposed by the language model.*$/i, '')
    .replace(/\b(?:mcp__\S+|rushes_\w+|\d{8}T\d{6}-(?:[a-f\d]{8}|unknown)|\w+:[a-f\d]{7,}|run[-_]\w{5,})\b/gi, 'the selection')
    .replace(/\b[a-z_]+\.[a-z_]+\b/g, key => key.split('.').join(' ').replaceAll('_', ' '))
    .replace(/\{[\s\S]*\}|\[\s*["{][\s\S]*\]/g, 'See details');
}
