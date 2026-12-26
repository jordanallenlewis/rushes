import { STEPS, stepInSentence, stepName } from './stepNames';
import type { Autonomy } from './autonomy.svelte';
import { fmtTime, type RunView } from './runModel';
import type { DirectionAnswer, ReviewPack, ThreadMessage } from './types';
import { edgeEffect } from './cutEdges';
import { stretches } from './words';
import { isUnsure as unsure } from './reviewFilters';
import { groupDecisions, type DecisionGroup } from './decisionGroups';
import type { Decided, Uncertain } from './agentModel';

export interface Point { at: number; label?: string; id?: string; part?: string }
export interface Pending {
  text: string; words?: string; point: Point | null; mode: 'ask' | 'change' | 'undo' | 'accept' | 'leave'; undo?: string; /** the answer whose suggestion is taken or left */ offer?: string; cancel?: () => void;
  /** the question this answers, so it is not asked again while the answer waits */
  about?: string;
  /** set when it goes out: how many messages the conversation had then */
  sent?: number;
  /** the server's id of a change that a run picks up; it and its answer join the conversation then */
  held?: string;
  /** why it could not be applied */
  why?: string;
}
export interface Answering {
  id: string; label: string; options: string[]; send: (choice: string, words: string) => void;
}

export function option(text: string, choices: string[]) {
  const clean = (s: string) => s.toLowerCase().replace(/[\p{P}\s]+/gu, ' ').trim();
  const value = clean(text);
  return value ? choices.find(c => clean(c) === value) : undefined;
}

export function wording(q: Uncertain) {
  if (questionLabel(q) === 'Captions') return 'Which lines should have captions?';
  const text = plain(q.question).trim().replace(/[.!]+$/, '');
  if (/[?？]$/.test(text)) return text;
  if (/^(what|how|which|should|do|would|where|when|is|can)\b/i.test(text)) return text + '?';
  if (!text && q.stage && Object.hasOwn(STEPS, q.stage)) return `What should I use for ${stepInSentence(q.stage)}?`;
  return text ? `What should I use for ${text}?` : `What should I use for ${questionLabel(q)}?`;
}

export function questionLabel(q: Uncertain) {
  if (q.stage === 'captions' || /caption/i.test(q.question + q.id)) return 'Captions';
  if (/opening/i.test(q.question)) return 'Opening';
  return q.stage ? stepName(q.stage) : plain(q.question).replace(/[?？]$/, '') || 'This edit';
}

export function used(q: Uncertain) {
  const value = plain(q.default || '');
  if (!value) return '';
  if (questionLabel(q) === 'Captions') {
    if (/^every sentence$/i.test(value)) return 'I used captions on every sentence.';
    if (/^key lines only$/i.test(value)) return 'I used captions on the key lines only.';
  }
  return `I chose “${value}”.`;
}

export function shouldAsk(level: Autonomy, important: boolean) {
  return level === 'hands-on' || (level === 'guided' && important);
}

export function question(text: string) {
  return /[?？]$|^(why|what|when|where|how|which|who|is|are|did|do you|can you explain|tell me|explain|describe|suggest)\b/i.test(text.trim());
}

export function estimate(run: RunView, previous: Record<string, number>) {
  // A conservative upper estimate. A warm cache can make the actual run shorter.
  const names = new Set([...run.order, ...Object.keys(previous).filter(name => !run.unneeded?.[name])]);
  return Math.ceil([...names].reduce((s, k) => s + (previous[k] || run.stages[k]?.secs || 0), 0));
}

// Sections whose decisions lie over the cut: whatever happens to them, the video stays as long as it is.
const OVER_CUT = /^(caption|chapter|graphic|overlay|move|broll|sfx|music|ambience|layout):/;
const OVER_CUT_KEYS = /^(captions|camoverlay|sound|graphics|moves)\./;
type Read = DirectionAnswer['changes'][number];

/** How much longer (or shorter, below 0) one change makes the video, in seconds; null when only the run can tell. */
function longerBy(c: Read, pack: ReviewPack | null): number | null {
  const d = c.decision;
  if (!d) return Object.keys(c.profile ?? {}).every((k) => OVER_CUT_KEYS.test(k)) ? 0 : null;
  if (OVER_CUT.test(d.id)) return 0;
  const gone = pack?.removed.find((r) => r.id === d.id);
  if (gone) return d.action === 'reject' ? gone.src1 - gone.src0 : 0;
  const piece = pack?.cuts.find((x) => x.id === d.id);
  if (!pack || !piece) return null;
  if (d.action === 'reject') return piece.out0 - piece.out1;
  const spans = (list: [number, number][]) => list.reduce((n, [a, b]) => n + b - a, 0);
  const w = d.words ? stretches(piece, d.words) : { out: [], back: [] };
  if (!d.edges) return d.words ? spans(w.back) - spans(w.out) : null;
  if (d.words) return null; // an edge and words at once: the run can tell
  const e = edgeEffect(pack, piece, d.edges.src0 ?? piece.src0, d.edges.src1 ?? piece.src1);
  if (e.refuse) return null;
  const out = (piece.sentences ?? []).filter((x) => e.gone.includes(x.sid)).map((x): [number, number] => [Math.max(x.src0, piece.src0), Math.min(x.src1, piece.src1)]);
  return spans(e.back.map((r) => [r.src0, r.src1])) + spans(e.longer) - spans(e.shorter) - spans(out);
}

/** Before a change that takes minutes: what was understood, where, and what it does to the length. '' when nothing was. */
export function understoodLine(read: DirectionAnswer | null, pack: ReviewPack | null): string {
  if (!read?.understood || !read.changes.length) return '';
  const said = read.changes.map((c) => {
    const at = c.t ?? pack?.cuts.find((x) => x.id === c.decision?.id)?.out0 ?? null;
    const text = plain(c.say).trim().replace(/[\s.;]+$/, '');
    return at === null || /\bat \d+:\d\d/.test(text.split(';')[0]) ? text : `At ${fmtTime(at)}: ${text[0].toLowerCase()}${text.slice(1)}`;
  });
  const by = read.changes.map((c) => longerBy(c, pack));
  const sum = by.some((n) => n === null) ? null : by.reduce<number>((n, x) => n + x!, 0);
  const length = sum === null ? '' : Math.abs(sum) < 0.05 ? ' The video stays as long as it is.' : ` The video gets about ${Math.abs(sum).toFixed(1)} s ${sum > 0 ? 'longer' : 'shorter'}.`;
  return sentence(said.join('; ')) + length;
}

/** `active`: a run is going; `during`: that run picks changes up, so only a part of the storyboard waits for its end. */
export function nextTurn(queue: Pending[], active: boolean, sending: boolean, during = false) {
  if (sending) return undefined;
  const open = queue.filter(turn => !turn.held && !turn.why);
  if (!active) return open[0];
  return open.find(turn => turn.mode === 'ask' || turn.mode === 'leave' || (during && !turn.point?.part));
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
export const sentence = (text: string) => {
  const t = text.trim().replace(/[\s.;,]+$/, '');
  return t ? t[0].toUpperCase() + t.slice(1) + (/[?!]$/.test(t) ? '' : '.') : '';
};
type Choice = Pick<Decided, 'choice' | 'why' | 'rejected'> & Partial<Decided>;
const isCut = (d: Choice) => /^(?:removed|trim):/.test(d.decision ?? '') && /^cut\b/.test(d.choice);

function moment(d: Choice) {
  const clock = d.choice.match(/\bat (\d+:\d\d)\b/)?.[1];
  const seconds = d.choice.match(/\bat (\d+(?:\.\d+)?)\s?s\b/)?.[1];
  const at = d.video_t ?? (seconds ? Number(seconds) : null);
  return at != null ? ' at ' + fmtTime(at) : clock ? ' at ' + clock : '';
}

// Stage subjects precede the colon. The value after it can be an entire diagnostic record.
function action(d: Choice) {
  const choice = d.choice.trim().replace(/\.$/, '');
  const at = moment(d);
  const skipped = /(?:^|: )(?:none(?: of them)?|off)$/i.test(choice);
  const zoom = /^(?:push[ -]in|(?:reaction-|region-)?punch[ -]in|pull[ -]out|zoom|ken-burns|screen-zoom)/i.test(choice);
  if (zoom) {
    const out = /^pull[ -]out|^zoom out/i.test(choice);
    const pct = Number(choice.match(/to (\d+)%/)?.[1]);
    const slight = pct && Math.abs(pct - 100) <= 10 ? ' a little' : '';
    return skipped ? `I skipped the zoom${at}` : `I zoomed ${out ? 'out' : 'in'}${slight}${at}`;
  }
  if (/^cut-cover|^screen-reframe|^drift/i.test(choice)) return skipped ? `I kept the framing still${at}` : `I adjusted the framing${at}`;
  if (/^dissolve|^crossfade/i.test(choice)) return skipped ? `I kept a direct cut${at}` : `I softened the cut${at}`;
  if (/^jump cut/i.test(choice)) return `I left the cut as it was${at}`;
  if (/^presenter full frame/i.test(choice)) return skipped ? `I kept the screen in view${at}` : `I showed you full screen${at}`;
  if (/^source card/i.test(choice)) return `I ${skipped ? 'left out' : 'showed'} the source${at}`;
  if (/^b-roll/i.test(choice) || d.stage === 'broll') return `I ${skipped ? 'skipped' : 'added'} a supporting clip${at}`;
  if (/^music\b/i.test(choice)) {
    const section = choice.match(/^music under ([^:]+)/i)?.[1];
    return `I ${skipped ? 'left out' : 'added'} music${section ? ' during ' + section : at}`;
  }
  if (/^room ambience/i.test(choice)) return skipped ? 'I left out background sound' : 'I added quiet background sound';
  if (/^track: audio stream/i.test(choice)) return 'I chose the recording of your voice';
  if (d.stage === 'sfx' || d.decision?.startsWith('sfx:')) return `I added a sound effect${at}`;
  if (/^take of line \d+/i.test(choice)) {
    const line = choice.match(/line (\d+)/)?.[1];
    return skipped ? `I couldn’t find a recording of line ${line}` : `I chose a take for line ${line}`;
  }
  if (/^retake labels/i.test(choice)) return 'I checked which lines you recorded more than once';
  if (/^short \d+:/i.test(choice)) return 'I kept the captions clear of graphics in the short video';
  if (/the caption band/i.test(choice)) return /left out/i.test(choice) ? 'I left out a graphic' : 'I moved a graphic';
  if (/^cold open:/i.test(choice)) return skipped ? 'I kept the original opening' : 'I opened with a line from later in the video';
  if (/^intro placement:/i.test(choice)) return /after_hook/.test(choice) ? 'I put the introduction after the opening lines' : 'I put the introduction first';
  if (/^chapter titles:/i.test(choice)) return /plan.chapters = false/.test(d.why) ? 'I left out chapter titles' : 'I chose the chapter titles';
  if (/^topic line:/i.test(choice)) return /^no transcript phrase/.test(d.why) ? 'I left out the topic summary' : 'I chose a short description of the topic';
  if (/^video title:/i.test(choice)) return `I chose the title “${choice.slice(12).trim()}”`;
  const subjects: Record<string, string> = {
    'picture hold': 'I held the last clear picture while you kept speaking',
    'earned-value selection': 'I left out some sentences',
    'word trim': 'I cut a few words', 'kept trim': 'I kept the words together',
    'short breath': 'I left a short pause for breath', 'short release': 'I shortened the pause after a word',
    'overlapping speech': 'I cut into the end of a word', 'end screen': 'I arranged the final screen',
  };
  const subject = choice.split(':')[0].toLowerCase();
  if (Object.hasOwn(subjects, subject)) return subjects[subject];
  if (skipped) return 'I passed over every option';
  const [first, ...rest] = choice.split(/\s+/);
  if (!/face track|matting|push-in|punch-in|jump cut|b-roll/i.test(choice) && rest.length && VERBS.has(first.toLowerCase()) && !/[:=_]| · /.test(choice.replace(/\d+:\d+/g, ''))) {
    return `I ${past(first)} ${rest.join(' ').replace(/\battempt\b/gi, 'take')}`;
  }
  if (d.stage === 'moves' || d.decision?.startsWith('move:')) return `I adjusted the framing${at}`;
  if (d.stage === 'graphics' || d.stage === 'camoverlay') return `I placed a graphic${at}`;
  if (d.stage === 'captions') return `I adjusted the captions${at}`;
  return !/matting|face track|pushed in/i.test(choice) && /^[\w ,’-]{1,60}$/.test(choice) && !choice.includes('_') ? `I chose “${choice}”` : `I made an editing choice${at}`;
}

// Only translate reasons we recognise. The original, including any numbers, is always available in Details.
const reasons: [RegExp, string][] = [
  [/^complete sentence and steadier pace/i, 'because you finished the sentence and spoke more steadily'],
  [/^the first one breaks off/i, 'because the first take ended early'],
  [/^covers the jump cut/i, 'to hide the cut'],
  [/^tightens a long pause/i, 'to make a long pause feel shorter'],
  [/^no complete take;/, 'because it included the most words from your script'],
  [/^last complete take;/, 'because it was the last time you finished the line'],
  [/^best complete take .*; clean$/, 'because you finished the line without stumbling'],
  [/^set in edits.json|^chapters set by hand|vetoed in review/, 'as you requested'],
  [/^no complete line that stands on its own/, 'because no later line worked on its own'],
  [/^salience .*stands on its own/, 'because the line makes sense on its own'],
  [/^dropped sentences .*earned value/, 'to spend less time on minor points'],
  [/kept those words so the ending stays whole/, 'to avoid cutting off a word'],
  [/^the captions keep one fixed position/, 'to keep the captions in the same place throughout the video'],
  [/^face after .* of screen$/, 'to bring you back into view'],
  [/^trigger phrase /, 'when you mentioned it'],
  [/^no source card: shorter than|^no B-roll: (too quick to read|would flash by)/, 'because there wasn’t enough time to read it'],
  [/^no B-roll: already shown/, 'because it already appeared earlier'],
  [/^no B-roll: contradicts the words/, 'because it didn’t match what you said'],
  [/^no licensed track fits|^no licensed ambience/, 'because I couldn’t find a suitable recording with permission to use it'],
  [/^the take.s own room tone/, 'from the room where you recorded'],
  [/track at .* bpm, inside the/, 'because its pace fits this section'],
  [/^sound.music_where = bookends/, 'to save it for the beginning and end'],
  [/^no .*: no visible jump/, 'because the cut was already smooth'],
  [/^no .*: text would go soft/, 'to keep the text sharp'],
  [/^no .*: .*too short to (zoom|move)/, 'because there wasn’t enough time for a smooth change'],
  [/^\d+-frame (morph cut|soft cut|crossfade)/, 'to make the change between shots less noticeable'],
  [/^(push-in toward|punch-in on|close-up on|ken-burns on|region punch-in|reaction punch-in)/, 'to draw attention to this part'],
  [/^transcript phrase from kept sentence/, 'using your own words'],
];

export function spoken(d: Choice): { did: string; why: string } {
  // something that was cut: its reason is a whole sentence already, the one every place shows (src/rushes/why_cut.py)
  if (isCut(d)) {
    const part = d.choice.replace(/^cut(?: at [\d.]+ s)?: /, '').replace(/[\s,.;:]+$/, '');
    const what = ['a sentence', 'some words', 'a part without words', 'a private sentence'].includes(part) ? part : `“${part}”`;
    return { did: `I took out ${what}${moment(d)}.`, why: `${d.why}.` };
  }
  const did = action(d);
  const reason = reasons.find(([pattern]) => pattern.test(d.why.trim()))?.[1];
  if (/keeps breaths/i.test(d.why)) return { did: sentence(did), why: 'I left room for natural breaths.' };
  return { did: sentence(reason ? did + ' ' + reason : did), why: '' };
}

export function decisionQuestion(d: Decided) {
  const did = action(d);
  const skipped = /(?:^|: )(?:none(?: of them)?|off)\.?$/i.test(d.choice);
  if (/^track: audio stream/i.test(d.choice)) {
    return { skipped: true, label: 'Voice track', context: sentence(did), ask: 'Is this the right voice track?', keep: 'Keep this track', remove: 'Choose another track' };
  }
  if (/^room ambience/i.test(d.choice)) {
    return { skipped, label: 'Background sound', context: sentence(did), ask: 'Should I add background sound?',
      keep: skipped ? 'Leave it out' : 'Keep background sound', remove: skipped ? 'Add background sound' : 'Remove background sound' };
  }
  if (skipped) {
    const what = did.includes('music') ? 'music' : did.includes('zoom') ? 'a zoom' : null;
    return {
      skipped, label: what === 'music' ? 'Music' : 'Edit', context: sentence(did), ask: what === 'music' ? 'Should I add music?' : 'Does it work better this way?',
      keep: 'Keep as is', remove: what ? 'Add ' + what : 'Try another option',
    };
  }
  const zoom = did.startsWith('I zoomed');
  const noun = zoom ? 'zoom' : /^dissolve/i.test(d.choice) ? 'dissolve' : d.stage === 'moves' ? 'camera move' : did.includes('music') ? 'music' : did.includes('sound effect') ? 'sound effect' : 'edit';
  const subject = zoom ? `the ${did.includes('a little') ? 'slight ' : ''}zoom` : 'this ' + noun;
  return {
    skipped, ask: `Does ${subject}${moment(d)} help?`, label: sentence(noun).slice(0, -1),
    keep: 'Keep ' + noun, remove: noun === 'music' ? 'Remove all music' : 'Remove ' + noun, context: zoom ? '' : sentence(did.replace(moment(d), '')),
  };
}

export function consideringLine(question: string) {
  const zoom = question.match(/^(?:punch-in|push-in) at ([\d.]+) s$/i);
  if (zoom) return `I’m comparing zoom options at ${fmtTime(Number(zoom[1]))}.`;
  return question.endsWith('?') ? plain(question) : 'I’m comparing the options for this edit.';
}

export function candidateLabel(label: string) {
  const scale = label.match(/^scale (\d+(?:\.\d+)?)$/);
  if (!scale) return plain(label);
  return Number(scale[1]) === 1 ? 'No zoom' : `Zoom to ${Math.round(Number(scale[1]) * 100)}%`;
}

/** Unsure: the agent says so and asks for a look. */
export { unsure };
/** At least this many sure choices of one kind fold into one quiet line. */
export const ROUTINE = 3;
export type DecisionRow =
  | { key: string; time: number; kind: 'decision'; decision: Decided }
  | { key: string; time: number; kind: 'routine'; group: DecisionGroup; items: Decided[]; same?: string };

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
/** Two decisions in a row that read the same are one line too: it says what they say, and how often. `merge` asks it for each
 *  row that follows another, so that a message between them keeps them apart. Null: two lines. */
export function joinRepeats<T extends { kind: string }>(last: T | DecisionRow, row: T | DecisionRow): DecisionRow | null {
  const items = isDecision(last) ? [last.decision] : isRoutine(last) && last.same ? last.items : [];
  if (!isDecision(row) || !items.length || reads(items[0]) !== reads(row.decision)) return null;
  const all = [...items, row.decision];
  return { key: 'same-' + items[0].id, time: (last as DecisionRow).time, kind: 'routine', group: groupDecisions(all)[0], items: all, same: spoken(items[0]).did };
}
const isDecision = (row: { kind: string }): row is Extract<DecisionRow, { kind: 'decision' }> => row.kind === 'decision';
const isRoutine = (row: { kind: string }): row is Extract<DecisionRow, { kind: 'routine' }> => row.kind === 'routine';
/** What a decision's message reads as. */
const reads = (d: Decided) => JSON.stringify([spoken(d), d.video_t == null ? null : fmtTime(d.video_t), d.takes?.id]);

const LINES: Partial<Record<string, (n: number) => string>> = {
  cuts: (n) => `Made ${n} cuts`, camera: (n) => `Made ${n} camera moves`, softcuts: (n) => `Softened ${n} cuts`, broll: (n) => `Added ${n} supporting clips`,
  sound: (n) => `Made ${n} sound choices`, layout: (n) => `Placed ${n} cards and graphics`, titles: (n) => `Wrote ${n} titles and texts`,
  skipped: (n) => `Passed over ${n} options`,
};
/** The quiet line of a folded group: "Made 12 camera moves". */
export function routineLine(group: Pick<DecisionGroup, 'id' | 'name'>, count: number): string {
  return LINES[group.id]?.(count) ?? `${group.name}: ${count} choices`;
}

/** Rows from the panel and the thread's messages, oldest first. A row that reads the same as the one before it is left out:
 *  of two that can be undone the newer stays, and once it is undone the older shows again. What the person said always stays. `join` makes one row of two that follow each other, or says null. */
export function merge<T extends { key: string; time: number; text?: string; undo?: boolean }>(items: T[], messages: ThreadMessage[], join?: (last: T, row: T) => T | null): ({ key: string; time: number } & ({ item: T; message?: never } | { message: ThreadMessage; item?: never }))[] {
  const turns = messages.map((message) => ({ key: message.id, time: Date.parse(message.at) / 1000 || 0, message, undo: !!message.undoable, text: message.from === 'you' ? undefined : plain(message.text) + (message.status === 'noted' ? ' (not applied)' : '') }));
  const all = [...items.map((item) => ({ key: item.key, time: item.time, item, undo: !!item.undo, text: item.text })), ...turns].sort((a, b) => a.time - b.time);
  const out: typeof all = [];
  for (const row of all) {
    const last = out.at(-1);
    const one = last && 'item' in last && 'item' in row ? join?.(last.item, row.item) : null;
    if (one) out[out.length - 1] = { key: one.key, time: one.time, item: one, undo: !!one.undo, text: one.text };
    else if (!row.text || row.text !== last?.text) out.push(row);
    else if (row.undo) out[out.length - 1] = row;
  }
  return out.map(({ text: _, undo: __, ...row }) => row);
}

export function plain(text: string) {
  return text.replace(/ The re-run starts at .+$/, '')
    .replace(/\s*\(proposed by the language model.*$/i, '')
    .replace(/\b(?:mcp__\S+|rushes_\w+|\d{8}T\d{6}-(?:[a-f\d]{8}|unknown)|\w+:[a-f\d]{7,}|run[-_]\w{5,})\b/gi, 'the selection')
    .replace(/\b[a-z_]+\.[a-z_]+\b/g, key => key.split('.').join(' ').replaceAll('_', ' '))
    .replace(/\{[\s\S]*\}|\[\s*["{][\s\S]*\]/g, 'See details');
}

// Messages that wait in line are kept in the tab's own storage, so a reload keeps them and a second tab never sends
// them too. Not in a cookie: other local servers can read those (lib/prefs.ts).
export interface Waiting { queue: Pending[]; undecided: { text: string; point: Point | null } | null }
const waitingKey = (take: string, profile: string) => `rushes.waiting.${take}/${profile}`;
export function readWaiting(take: string, profile: string): Waiting {
  try {
    const saved = JSON.parse(sessionStorage.getItem(waitingKey(take, profile)) ?? 'null') as Partial<Waiting> | null;
    const queue = Array.isArray(saved?.queue) ? saved.queue.filter(q => typeof q?.text === 'string' && ['ask', 'change', 'undo', 'accept', 'leave'].includes(q.mode)) : [];
    return { queue, undecided: typeof saved?.undecided?.text === 'string' ? saved.undecided : null };
  } catch {
    return { queue: [], undecided: null };
  }
}
export function keepWaiting(take: string, profile: string, { queue, undecided }: Waiting): void {
  try {
    if (queue.length || undecided) sessionStorage.setItem(waitingKey(take, profile), JSON.stringify({ queue, undecided }));
    else sessionStorage.removeItem(waitingKey(take, profile));
  } catch {
    /* private mode: they last until the page closes */
  }
}
/** Whether a message that was on its way when the page closed is in the conversation now. */
export function arrived(turn: Pending, messages: ThreadMessage[]): boolean {
  if (turn.sent === undefined) return false;
  if (turn.offer) return messages.some(m => m.id === turn.offer && m.offer?.state !== 'open');
  if (turn.undo) return messages.some(m => m.id === turn.undo && !m.undoable);
  return messages.slice(turn.sent).some(m => m.from === 'you' && m.text.trim() === (turn.words ?? turn.text).trim());
}
