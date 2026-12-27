<script lang="ts">
  // The agent, in one conversation: what it does now, what it decided and why (one short message each, in its own
  // words), what it is not sure about, what it asks, and a box to talk to it. Routine choices fold into one quiet line;
  // a single open question follows the history, beside the answer box.
  import { tick, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { CopilotLevel } from '../lib/types';
  import type { Session } from '../lib/session.svelte';
  import { headline, fmtTime, leadStage, type RunView } from '../lib/runModel';
  import type { RunSummary } from '../lib/runState';
  import { stepName } from '../lib/stepNames';
  import { videoChoice } from '../lib/agentModel';
  import type { Candidate, Considering, Decided, Uncertain } from '../lib/agentModel';
  import { confidenceWord } from '../lib/decisionGroups';
  import { seek } from '../lib/seek.svelte';
  import type { Change, Operation } from '../lib/editLog';
  import Icon from './Icon.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import ThreadPanel from './ThreadPanel.svelte';
  import CopilotChoice from './CopilotChoice.svelte';
  import CopilotPanel from './CopilotPanel.svelte';
  import HealthLine from './HealthLine.svelte';
  import { noticeEntries, type NoticeEntry } from '../lib/noticeLines';
  import { DECISION_ID } from '../lib/changes';
  import StrategyQuestion from './StrategyQuestion.svelte';
  import { upTo, TITLE_MOST, type Decision } from '../lib/storyboard';
  import { autonomy } from '../lib/autonomy.svelte';
  import { startsLower } from '../lib/autonomy-text';
  import { candidateLabel, consideringLine, decisionQuestion, questionLabel, used, decisionRows, joinRepeats, plain, routineLine, shouldAsk, spoken, unsure, type Answering, option, wording, type Point, type DecisionRow } from '../lib/conversation';

  let { s, summary, readOnly = false, onclose, tabbed = false, copilot = $bindable('off'), count = $bindable(0), blocking = $bindable(false) }: {
    s: Session; summary: RunSummary; readOnly?: boolean; onclose?: () => void; tabbed?: boolean; copilot?: CopilotLevel; count?: number; blocking?: boolean;
  } = $props();
  let menu = $state(false);
  let controls = $state<HTMLDivElement>();
  let trigger = $state<HTMLButtonElement>();
  const closed = $derived(s.answers.closed);
  const answered = $derived(s.answers.count);
  let playing = $state('');
  let player = $state<HTMLVideoElement>();
  let expanded = $state('');
  let unavailable = $state(false);
  let open = $state<string[]>([]);
  let decided = $state<HTMLButtonElement>();
  let thread = $state<ReturnType<typeof ThreadPanel>>();
  /** questions whose answers wait in line (also after a reload) */
  let waiting = $state<string[]>([]);

  const a = $derived({
    ...s.agent,
    considering: s.agent.considering && s.agent.considering.candidates.length > 1 &&
      !s.run.unneeded?.[s.agent.considering.stage ?? ''] ? s.agent.considering : null,
    uncertain: s.agent.uncertain.filter(q => !s.run.unneeded?.[q.stage ?? ''] && new Set(choices(q)).size > 1),
    decisions: s.agent.decisions.filter(d => videoChoice(d, s.run.unneeded)),
  });
  const r = $derived(s.run);
  const runId = $derived(a.run);
  $effect(() => {
    const run = runId;
    untrack(() => {
      if (s.answers.run !== run) s.answers = { run, count: 0, closed: {} };
      playing = expanded = '';
      open = [];
    });
  });
  // Now comes from the same run state as the status strip, so the two can never disagree. The agent's own `now`/`next`
  // events are not used here: they are recorded narration and can lag the pipeline.
  const lead = $derived(leadStage(r, s.lastSecs));
  const live = $derived(summary.kind === 'running' || summary.kind === 'starting' || summary.kind === 'paused');
  const canWrite = $derived(!readOnly && (!!app.caps.thread || (!!app.caps.feedback && s.fbAvailable !== false)));
  const asking = $derived(!summary.needsYou && canWrite && autonomy.level !== 'hands-off');
  // What the whole video should be (storyboard/strategy.py). The level says which open decisions are asked; one that the
  // person takes back into their own hands is asked at any level.
  const strategy = $derived(s.board?.strategy ?? null);
  const boardAsks = $derived.by((): Decision[] => {
    if (!strategy || summary.needsYou?.group || !canWrite || s.board?.busy) return [];
    const by = new Map(strategy.decisions.map(d => [d.id, d]));
    const mine = s.board?.reopened;
    const ids = [...(mine ? [mine] : []), ...(strategy.ask[autonomy.level] ?? []).filter(id => id !== mine && !closed[id] && !waiting.includes(id))];
    return ids.flatMap(id => by.get(id) ?? []);
  });
  /** The same answer for the third time: asked once, before the next question. */
  const offer = $derived.by(() => {
    const o = strategy?.offer;
    const d = o && strategy.decisions.find(x => x.id === o.what);
    if (!o || !d || kept || !canWrite || s.board?.busy || s.board?.reopened || autonomy.level === 'hands-off') return null;
    return { ...o, about: d.about, chosen: d.chosen, id: 'offer-' + o.what };
  });
  const settledOn = $derived(strategy?.decisions.filter(d => d.chosen && !boardAsks.includes(d)) ?? []);
  const questions = $derived(a.uncertain.filter(q => !s.board && asking && canWrite && shouldAsk(autonomy.level, !q.assumption) && !closed[q.id] && !waiting.includes(q.id) && !given(q.id)));
  const decisions = $derived(a.decisions.filter(d => !s.board && unsure(d) && asking).reverse());
  const doubts = $derived(decisions.filter(d => !closed[key(d)] && !waiting.includes(key(d)) && !given(key(d)) && !(d.decision && s.fb.votes[d.decision])));
  const remaining = $derived(Number(!!offer) + boardAsks.length + questions.length + doubts.length);
  $effect(() => { count = remaining + Number(blocking); });
  const plan = $derived(boardAsks[0]);
  const ask = $derived(questions[0]);
  const doubt = $derived(doubts[0]);
  const target = $derived.by((): Answering | null => {
    if (offer) return { id: offer.id, label: 'Stop asking', options: [YES, NO], send: value => option(value, [YES]) ? void keep(true) : option(value, [NO]) ? void keep(false) : app.toast('info', 'Choose one of the two answers.') };
    if (plan) return { id: plan.id, label: plan.about, options: [...plan.options.map(o => o.label), 'You decide'], send: reply };
    if (ask) return { id: ask.id, label: questionLabel(ask), options: ask.default ? [...choices(ask), 'Keep it'] : choices(ask), send: answer };
    if (doubt) {
      const q = decisionQuestion(doubt);
      return { id: key(doubt), label: q.label, options: [q.keep, q.remove, 'Keep it'], send: (value, words) => decide(doubt, value, words) };
    }
    return null;
  });
  const finished = $derived(app.route.view === 'run' ? [] : r.order.filter(k => r.stages[k]?.status === 'done'));
  const notices = $derived(s.board ? [] : noticeEntries(r.notices, summary.failure?.checks));
  function activity(name: string) { return headline(name, r.cutMode); }

  /** What an edit is called, with an answer in the person's own words kept whole: the history holds only its beginning. */
  function called(op: Operation & { set: unknown[]; say: string }): string {
    const words = (op.set as Change[]).flatMap(c => c.entry.startsWith('strategy/') && 'to' in c ? (c.to as { words?: string }).words ?? [] : [])[0];
    const at = words ? op.say.indexOf(words.slice(0, 12)) : -1;
    return op.say.endsWith('…') && at >= 0 ? op.say.slice(0, at) + words : op.say;
  }
  const sentenceOf = (t: string) => t[0].toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? '' : '.');
  const lower = (t: string) => (/^[A-Z][a-z]/.test(t) ? t[0].toLowerCase() + t.slice(1) : t);
  const nowLine = $derived.by((): { text: string; detail: string; waiting: boolean } | null => {
    if (summary.needsYou) return { text: 'Waiting for you', detail: summary.needsYou.group ? `Sign off the ${summary.needsYou.group} to continue.` : summary.needsYou.next === 'build' ? `${summary.needsYou.title}.` : 'Approve the storyboard to continue.', waiting: true };
    if (s.board?.busy) return { text: 'Making the storyboard', detail: '', waiting: false };
    if (summary.kind === 'paused') return { text: 'Paused', detail: 'Your work is saved.', waiting: true };
    if (!live) return null;
    if (!lead) return { text: summary.headline, detail: '', waiting: false };
    const next = r.order.slice(r.order.indexOf(lead.name) + 1).find((n) => r.stages[n]?.status === 'waiting');
    return { text: activity(lead.name), detail: next ? `Next, ${lower(activity(next))}.` : '', waiting: false };
  });

  // ---- the rows of the log ----
  type Row = DecisionRow
    | { key: string; time: number; kind: 'steps' }
    | { key: string; time: number; kind: 'resolved'; text: string }
    | { key: string; time: number; kind: 'note'; text: string; notice: NoticeEntry }
    | { key: string; time: number; kind: 'op'; text?: string; undo: boolean; op: Operation & { set: unknown[]; say: string } };
  const ops = $derived((s.board?.operations ?? []).filter((op): op is Operation & { set: { entry: string }[]; say: string } =>
    'set' in op && !!op.say && op.set.some(c => /^(beats\/|order\/|strategy\/|title$|brief$)/.test(c.entry))));
  const savedNote = 'Saved as a note. The video has not changed.';
  const rows = $derived<Row[]>([
    ...(finished.length ? [{ key: 'steps', time: r.started ?? 0, kind: 'steps' as const }] : []),
    ...decisionRows(a.decisions.filter(d => !decisions.includes(d))),
    ...Object.entries(closed).filter(([, v]) => v.line).map(([id, v]) => ({ key: 'closed-' + id, time: v.time, kind: 'resolved' as const, text: v.line })),
    ...a.uncertain.filter(u => !questions.includes(u) && !closed[u.id] && used(u)).map(u => ({
      key: 'choice-' + u.id, time: u.t, kind: 'resolved' as const, text: given(u.id) ? savedNote : used(u),
    })),
    ...a.resolved.map((u, i) => ({ key: 'resolved-' + i, time: u.t, kind: 'resolved' as const, text: plain(u.question + ' ' + u.answer) })),
    ...notices.map(notice => ({ key: 'note-' + notice.line, time: notice.t, kind: 'note' as const, text: notice.line, notice })),
    ...ops.map((op) => {
      const undo = !s.board?.state.undone.includes(op.op); // one that is undone is struck through: it does not read the same
      return { key: 'op-' + op.op, time: Date.parse(op.at) / 1000 || 0, kind: 'op' as const, op, undo, text: op.say.includes('\n') ? undefined : (undo ? '' : 'undone: ') + op.say };
    }),
  ]);
  const filled = $derived(!!a.considering || !!a.resolved.length || !!a.uncertain.length || !!decisions.length || !!s.board?.now);
  const examples = $derived.by(() => {
    if (summary.needsYou || a.considering || answered) return [];
    if (s.board) return ['Make it shorter', 'Why this order?'];
    if (lead && /blur|background/i.test(activity(lead.name))) return ['Why blur the background?', 'Use less blur'];
    if (a.decisions.some(d => d.stage === 'moves')) return ['Why did you zoom in?', 'Fewer zooms'];
    if (r.stages.captions) return ['How did you place the captions?', 'Bigger captions'];
    if (r.stages.cut) return ['What did you leave out?', 'Make the opening shorter'];
    return [];
  });
  function choices(q: Uncertain) {
    return q.default && !option(q.default, q.options) ? [q.default, ...q.options] : q.options;
  }
  function close(id: string, line: string, question = true) {
    closed[id] = { time: Date.now() / 1000, line };
    if (question) s.answers.count++;
    void advance();
  }
  function request(id: string, text: string, words: string, point: Point | null = null) {
    if (!canWrite || closed[id]) return;
    const question = target?.id === id;
    close(id, '', question);
    const run = runId;
    function cancel() {
      if (run !== runId) return;
      delete closed[id];
      if (question) s.answers.count--;
    }
    if (app.caps.thread) thread?.request(text, words, point, id, cancel);
    else {
      s.edit((fb, changes) => ({ fb, changes: [...changes, { id, answer: true, label: text }] }));
      void s.saveFeedback().then(ok => {
        if (run === runId && closed[id]) closed[id].line = ok ? savedNote : 'Could not save the note. The video has not changed.';
      });
    }
  }
  function answer(value: string, words = value) {
    if (!ask) return;
    if (ask.default && option(value, [ask.default, 'Keep it'])) return close(ask.id, 'Kept: ' + lower(ask.default));
    const subject = questionLabel(ask);
    const previous = ask.default ? ', instead of ' + lower(ask.default) : '';
    request(ask.id, subject + ': ' + lower(value) + previous, words);
  }
  function pick(c: Considering, cand: Candidate, words = 'Use ' + lower(candidateLabel(cand.label))) {
    if (cand.recommended) return close(c.id, 'Kept: ' + lower(cand.label), false);
    request(c.id, c.question + ': use ' + lower(candidateLabel(cand.label)), words);
  }
  function matchTake(text: string) {
    const choices = a.considering ? [a.considering] : a.decisions.flatMap(d => d.takes ? [d.takes] : []).filter(c => !closed[c.id]);
    if (choices.length !== 1) return false;
    const c = choices[0];
    const cand = c.candidates.find(x => option(text, [candidateLabel(x.label), 'Use ' + candidateLabel(x.label)]));
    if (!cand || closed[c.id]) return false;
    pick(c, cand, text);
    return true;
  }
  function rejectGroup(id: string, name: string) {
    if (!canWrite) return app.toast('info', 'Choose a writable profile to reject decisions.');
    const changeId = `agent-group:${id}`;
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((x) => x.id !== changeId), { id: changeId, value: { reject: id }, label: `reject: ${name}` }] }));
    app.toast('ok', `Marked ${name} for a change. Save feedback to send it.`);
  }
  function show(t: number | undefined) {
    if (t == null) return;
    if (s.review) s.review.seek(t);
    else seek.request(t);
  }
  /** Change: the box gets the moment as its reference and the caret, so the person says what it should be instead. */
  function change(d: Decided) {
    s.point = { at: d.video_t ?? 0, ...(d.decision ? { id: d.decision } : {}), label: decisionQuestion(d).label };
    thread?.focus();
  }
  export function reveal(focus = false) { thread?.reveal(focus); }
  export function hide() { playing = expanded = ''; menu = false; }
  function given(id: string) { return s.changes.find(c => c.id === id && c.answer); }
  const titled = (d: Decision, said: string) => d.about + (d.about.endsWith('?') ? ' ' : ': ') + said;
  function reply(value: string, words = value) {
    if (!s.board || !plan) return;
    const d = plan;
    if (value === 'You decide') return void settle(titled(d, 'left to Rushes'), d.handed);
    const pick = d.options.find(o => o.label === value);
    if (pick) return void settle(pick.say, pick.set);
    const text = value.replace(/\s+/g, ' ').trim();
    const own = 'strategy/' + d.id;
    /** The person's own words: the earlier answer goes, and the edit names its entries like every other answer. */
    const answer = (entry: string, to: string): Change[] => {
      const rest = d.clear.filter(c => c.entry !== entry && c.entry !== own);
      return [...rest, { entry, to }, { entry: own, to: { choice: 'own', by: 'person', words: text, entries: [entry] } }];
    };
    const say = upTo(titled(d, text), 180);
    if (d.free === 'title') void settle(say, answer('title', upTo(text, TITLE_MOST)));
    else if (d.free === 'brief') {
      const brief = d.id === 'point' ? text : [d.brief, d.ask + ' ' + text].filter(Boolean).join('\n');
      const before = s.board.operations.length;
      void settle(say, answer('brief', brief)).then(() => {
        // an answer that names a line which is said opens the video with it
        const moved = s.board?.operations.slice(before).some(op => 'set' in op && op.set.some(c => c.entry === 'strategy/' + d.id) && op.set.some(c => c.entry.startsWith('order/') && 'to' in c));
        if (moved) app.toast('ok', 'The video opens with this line now.');
        else if (!strategy?.again) app.toast('info', 'Noted. An AI service is needed to rewrite the storyboard from your own words.');
      });
    } else {
      s.board.reopened = null;
      request(d.id, d.ask + ' ' + value, words, { at: 0, id: 'board:' });
    }
  }
  const YES = 'Put it in my profile', NO = 'No, keep asking';
  let kept = $state<{ about: string; chosen: string; profile: string; undo: number | null; keys: string[]; own: boolean; undone: boolean } | null>(null);
  let keeping = $state(false);
  /** The answer goes into the person's own profile, or is never offered again. Nothing about this video changes. */
  async function keep(yes: boolean) {
    const o = offer;
    if (!o || keeping) return;
    keeping = true;
    try {
      const got = await app.client.profileLearnAnswer(s.profile, yes ? { accept: o.keys, ...(o.own ? {} : { name: o.name }) } : { reject: o.keys });
      s.answers.count++;
      if (yes) kept = { about: o.about, chosen: o.chosen, profile: got.profile ?? o.name, undo: got.undo ?? null, keys: o.keys, own: o.own, undone: false };
      await s.board!.again();
    } catch (e) { app.error(e, 'Could not save your answer'); } finally { keeping = false; }
    await tick();
    if (yes) keptLine?.focus({ preventScroll: true });
    else thread?.reveal(boardAsks.length > 0);
  }
  async function takeBack() {
    if (!kept?.undo || keeping) return;
    keeping = true;
    try {
      await app.client.restoreProfile(kept.profile, kept.undo);
      await app.client.profileLearnAnswer(s.profile, { reject: kept.keys }); // taking it back is a no: it is not offered again
      kept.undone = true;
      await s.board!.again();
    } catch (e) { app.error(e, 'Could not take it back'); } finally { keeping = false; }
    await tick();
    keptLine?.focus({ preventScroll: true });
  }
  let keptLine = $state<HTMLElement>();
  /** One answer, then the next question once the server has weighed it. */
  async function settle(say: string, set: Change[]) {
    const here = document.activeElement;
    s.answers.count++;
    try { await s.board!.decide(say, set); } catch (e) { app.error(e, 'Could not make the storyboard again'); }
    await tick();
    if (!here || here.isConnected) return;
    thread?.reveal(boardAsks.length > 0);
    if (!boardAsks.length) decided?.focus({ preventScroll: true }); // not the message box: there, Undo would mean the text
  }
  function reopen(d: Decision) {
    if (!s.board) return;
    delete closed[d.id];
    s.board.reopened = d.id;
    void tick().then(() => thread?.reveal(true));
  }
  function key(d: Decided) { return `${a.run ?? ''}/${d.id}`; }
  function decide(d: Decided, value: string, words = value) {
    const q = decisionQuestion(d);
    if (option(value, [q.keep, 'Keep it'])) return close(key(d), 'Kept: ' + lower(q.label));
    const id = d.decision && DECISION_ID.test(d.decision) ? d.decision : undefined;
    const point = id || d.video_t != null ? { at: d.video_t ?? 0, id } : null;
    const when = d.video_t == null ? '' : ' at ' + fmtTime(d.video_t);
    const text = value === q.remove ? value + when : q.label + when + ' — ' + value;
    request(key(d), text, words, point);
  }
  async function advance() {
    const here = document.activeElement;
    await tick();
    if (here && !here.isConnected) thread?.reveal(true);
  }
  async function inspect(d: Decided) {
    if (!onclose) return show(d.video_t);
    unavailable = false;
    expanded = expanded === key(d) ? '' : key(d);
    await tick();
    thread?.reveal();
  }
  let confirmReject = $state<{ id: string; name: string; count: number } | null>(null);
  const toggle = (key: string) => (open = open.includes(key) ? open.filter((k) => k !== key) : [...open, key]);
  const preview = (p?: string) => (p ? app.client.preview(s.take, s.profile, p) : null);
  const ago = (t: number) => (r.started ? fmtTime(Math.max(0, t - r.started)) : '');
  /** The kept frame nearest to a moment of the video, for the small picture of an unsure choice. */
  function frameAt(t: number | undefined): string | null {
    if (t == null) return null;
    let best: { src: string; distance: number } | null = null;
    for (const frames of Object.values(s.frames.byStage)) for (const f of frames) {
      const distance = Math.abs(f.t_out - t);
      if (distance < 2 && (!best || distance < best.distance)) best = { src: f.src, distance };
    }
    return best?.src ?? null;
  }
  const modes = [
    ['hands-off', 'Hands-off', 'I decide everything, write down why, and skip sign-off.'],
    ['guided', 'Guided', 'I decide, and ask only what I cannot know.'],
    ['hands-on', 'Hands-on', 'We decide together, one thing at a time. I wait for your sign-off after the cut and before the final video.'],
  ] as const;
</script>

{#snippet details(d: Decided)}
  {@const sure = confidenceWord(d.confidence)}
  <div class="facts">
    {#if sure.word}<p>How sure: {sure.word.toLowerCase()}, {sure.pct}%</p>{/if}
    {#if d.rejected.length}<p>Instead of: {d.rejected.map((x) => x.label + (x.why ? ` (${x.why})` : '')).join('; ')}</p>{/if}
    <p>{d.stage ? stepName(d.stage) : ''}{ago(d.t) ? ` · ${ago(d.t)} into the run` : ''}{d.video_t != null ? ` · at ${fmtTime(d.video_t)} in the video` : ''}</p>
    {#if d.why}<p>{plain(d.why)}</p>{/if}
  </div>
{/snippet}

{#snippet disclosure(d: Decided)}
  <button class="btn sm ghost" aria-label="Details: {spoken(d).did}" aria-expanded={open.includes(d.id)} onclick={() => toggle(d.id)}>
    Details<Icon name={open.includes(d.id) ? 'chevron-down' : 'chevron-right'} size={12} />
  </button>
{/snippet}

{#snippet said(d: Decided)}
  {@const words = spoken(d)}
  <div class="msg" data-testid="agent-decision">
    <div class="sentence">
      <p>{#if d.video_t != null && !/\d+:[0-5]\d/.test(words.did)}<button class="time num" onclick={() => show(d.video_t)}>{fmtTime(d.video_t)}</button>{' '}{/if}{@render timed(words.did, d.video_t)}{words.why ? ' ' : ''}{#if words.why}<span class="why">{words.why}</span>{/if}</p>
      <button class="btn sm ghost dots" aria-label="Actions for {words.did}" aria-expanded={open.includes('actions-' + d.id)} onclick={() => toggle('actions-' + d.id)}>…</button>
    </div>
    {#if open.includes('actions-' + d.id)}
      <div class="acts">
        {#if d.video_t != null && !s.board}<button class="btn sm ghost" onclick={() => show(d.video_t)}>Show me</button>{/if}
        {#if !readOnly}<button class="btn sm ghost" onclick={() => change(d)}>Change</button>{/if}
        {@render disclosure(d)}
      </div>
    {/if}
    {#if d.takes && !closed[d.takes.id]}
      <!-- it is decided: the takes stay one quiet line until somebody wants to hear them -->
      <button class="foldline" aria-expanded={open.includes('takes-' + d.id)} onclick={() => toggle('takes-' + d.id)}>Compare {d.takes.candidates.length} takes<Icon name={open.includes('takes-' + d.id) ? 'chevron-down' : 'chevron-right'} size={14} /></button>
      {#if open.includes('takes-' + d.id)}{@render comparison(d.takes)}{/if}
    {/if}
    {#if open.includes(d.id)}{@render details(d)}{/if}
  </div>
{/snippet}

{#snippet timed(text: string, at?: number)}
  {#each text.split(/(\b\d+:[0-5]\d\b)/g) as part, i}
    {#if i % 2 && !s.board}
      {@const clock = part.split(':').map(Number)}
      <button class="time" onclick={() => show(at != null && fmtTime(at) === part ? at : clock[0] * 60 + clock[1])}>{part}</button>
    {:else}{part}{/if}
  {/each}
{/snippet}

{#snippet uncertain(d: Decided)}
  {@const q = decisionQuestion(d)}
  {@const words = spoken(d)}
  <div class="msg" data-testid="agent-decision">
    <p>{@render timed(words.did, d.video_t)} <span class="why">{words.why ? words.why + ' ' : ''}{q.ask}</span></p>
    {#if d.video_t != null}
      {@const at = d.video_t}
      {@const frame = frameAt(at)}
      <button class="moment" aria-expanded={onclose ? expanded === key(d) : undefined} onclick={() => inspect(d)}>
        {#if frame && expanded !== key(d)}<img src={frame} alt="" />{:else}<Icon name="eye" />{/if}
        Preview at {fmtTime(at)}
      </button>
      {#if onclose && expanded === key(d)}
        {#if unavailable}<small>This preview isn’t available yet.</small>
        {:else if s.review}
          <!-- svelte-ignore a11y_media_has_caption -->
          <video aria-label="Preview at {fmtTime(at)}" src={s.review.src} controls playsinline preload="metadata"
            onloadedmetadata={e => e.currentTarget.currentTime = at + (s.review?.off ?? 0)} onerror={() => unavailable = true}></video>
        {:else}
          <img class="preview" src={app.client.beforeAfter(s.take, s.profile, 'render', at, 'after')} alt="Preview at {fmtTime(at)}"
            onload={() => thread?.reveal()} onerror={e => {
              if (frame && e.currentTarget.getAttribute('src') !== frame) e.currentTarget.setAttribute('src', frame);
              else unavailable = true;
            }} />
        {/if}
      {/if}
    {/if}
    <div class="choices">
      <button class="btn sm" onclick={() => decide(d, q.keep)}><Icon name="check" size={14} /><span class="sr-only">Current:</span> {q.keep}</button>
      <button class="btn sm" onclick={() => decide(d, q.remove)}>{q.remove}</button>
    </div>
    <div class="acts">{@render disclosure(d)}</div>
    {#if open.includes(d.id)}{@render details(d)}{/if}
  </div>
{/snippet}

{#snippet row(item: Row)}
  {#if item.kind === 'decision'}{@render said(item.decision)}
  {:else if item.kind === 'resolved'}<div class="msg"><small>{@render timed(item.text)}</small></div>
  {:else if item.kind === 'routine'}
    <div class="msg fold enter">
      <button class="foldline" aria-expanded={open.includes(item.key)} onclick={() => toggle(item.key)}><Icon name="check" size={14} />{item.same ? `${item.same.replace(/\.$/, '')} (${item.items.length} times)` : routineLine(item.group, item.items.length)}</button>
      {#if open.includes(item.key)}
        <div class="folded">
          {#each item.items as d (d.id)}{@render said(d)}{/each}
          {#if !readOnly && !item.same}<div class="acts"><button class="btn sm ghost" onclick={() => (confirmReject = { id: item.group.id, name: item.group.name, count: item.items.length })}>Reject all</button></div>{/if}
        </div>
      {/if}
    </div>
  {:else if item.kind === 'steps'}
    <div class="msg fold enter">
      <button class="foldline" aria-expanded={open.includes('steps')} onclick={() => toggle('steps')}><Icon name="check" size={14} />{finished.length} {finished.length === 1 ? 'step' : 'steps'} completed<Icon name={open.includes('steps') ? 'chevron-down' : 'chevron-right'} size={12} /></button>
      {#if open.includes('steps')}
        <ul class="folded steps">{#each finished as name}<li>{activity(name)}<span class="num">{r.stages[name].cache === 'hit' ? 'Reused' : fmtTime(r.stages[name].secs ?? 0)}</span></li>{/each}</ul>
      {/if}
    </div>
  {:else if item.kind === 'note'}<HealthLine entry={item.notice} {show} />
  {:else if item.kind === 'op'}
    {@const off = s.board?.state.undone.includes(item.op.op)}
    {@const lines = called(item.op).split('\n')}
    {#if lines.length > 1}<div class="msg you">{lines.slice(0, -1).join('\n')}</div>{/if}
    <div class="msg enter"><p class:off>{lines.at(-1)}.</p>
      <div class="acts"><button class="btn sm" disabled={readOnly} onclick={() => off ? s.board?.putBack(item.op.op) : s.undoOnBoard(item.op.op)}>{off ? 'Put back' : 'Undo'}</button></div>
    </div>
  {/if}
{/snippet}

{#snippet comparison(c: Considering)}
  <section class="msg enter" aria-label="Deciding between">
    <p>{#if c.question.startsWith('Script line ')}Which take should I use for {lower(c.question)}?{:else}{@render timed(consideringLine(c.question))}{/if}</p>
    {#each c.candidates as cand (cand.id)}
      {@const name = candidateLabel(cand.label)}
      {@const playId = c.id + '/' + cand.id}
      <div class="cand">
        {#if preview(cand.preview)}<img src={preview(cand.preview)} alt="" />{/if}
        <div class="what">
          <b>{name}</b>
          {#if cand.recommended}<small>Recommended</small>{/if}
          {#if cand.evidence}<small>{plain(cand.evidence)}</small>{/if}
        </div>
        {#if canWrite}<button class="btn sm" onclick={() => pick(c, cand)}>Use {lower(name)}</button>{/if}
        {#if cand.source && cand.start != null && cand.start >= 0 && cand.duration != null && cand.duration > 0 && app.caps.source_media}
          {@const start = cand.start}
          {@const end = start + cand.duration}
          <button class="btn sm ghost play" aria-label="Play {name} at {fmtTime(start)}, {cand.duration.toFixed(1)} seconds long" onclick={() => {
            playing = playId;
            void tick().then(() => {
              if (player) {
                player.currentTime = start;
                void player.play().catch(() => {});
              }
            });
          }}>
            <Icon name="play" size={14} />{fmtTime(start)} · {cand.duration.toFixed(1)} s
          </button>
          {#if playing === playId}
            <!-- svelte-ignore a11y_media_has_caption -->
            <video bind:this={player} controls playsinline aria-label={name} src={app.client.source(s.take, cand.source)}
              ontimeupdate={e => { if (e.currentTarget.currentTime >= end) { e.currentTarget.pause(); e.currentTarget.currentTime = start; } }}></video>
          {/if}
        {/if}
      </div>
    {/each}
    {#if c.criteria.length || c.candidates.some(cand => cand.score != null)}
      <details class="more"><summary>Details <Icon name="chevron-down" size={12} /></summary>
        {#if c.criteria.length}<p>{c.question} {c.criteria.join(', ')}</p>{/if}
        {#each c.candidates.filter(cand => cand.score != null) as cand (cand.id)}<p>{candidateLabel(cand.label)}, score: {cand.score}</p>{/each}
      </details>
    {/if}
  </section>
{/snippet}

{#snippet tail()}
  {#if app.caps.copilot && !s.active && s.review}
    <CopilotPanel take={s.take} profile={s.profile} list={s.review.list} seek={s.review.seek} bind:hasCopilot={s.hasCopilot}
      readOnly={readOnly || !app.caps.feedback || s.fb.dirty || s.review.saving} />
  {/if}
  {#if a.considering && !closed[a.considering.id]}{@render comparison(a.considering)}{/if}
  {#if settledOn.length}
    <!-- everything that is decided, by whom and why: one quiet line until somebody wants to know, or to decide it -->
    <div class="msg fold" data-testid="agent-decided">
      <button class="foldline" bind:this={decided} aria-expanded={open.includes('decided')} onclick={() => toggle('decided')}><Icon name="check" size={14} />{settledOn.length} {settledOn.length === 1 ? 'thing' : 'things'} decided about the video<Icon name={open.includes('decided') ? 'chevron-down' : 'chevron-right'} size={12} /></button>
      {#if open.includes('decided')}
        <dl class="folded">
          {#each settledOn as d (d.id)}
            <div>
              <dt>{d.about}<small>{d.by === 'person' ? 'You decided' : d.by === 'agent' ? 'Your AI agent decided' : d.state === 'known' ? 'Already known' : 'I decided'}</small></dt>
              <dd>{d.chosen}{#if d.why && d.by === 'rushes'}<small class="why">{sentenceOf(d.why)}</small>{/if}</dd>
              {#if canWrite && (d.options.length > 1 || d.unknown)}<dd><button class="btn sm ghost" disabled={!s.board?.settled} aria-label="Let me decide this: {d.about}" onclick={() => reopen(d)}>{d.by === 'person' ? 'Change it' : 'Let me decide this'}</button></dd>{/if}
            </div>
          {/each}
        </dl>
      {/if}
    </div>
  {/if}
  {#if kept}
    <div class="msg" data-testid="agent-kept" tabindex="-1" bind:this={keptLine}>
      {#if kept.undone}<p>Taken back. I keep asking about {lower(kept.about)}.</p>
      {:else}
        <p>{kept.about}: “{kept.chosen}” is now part of <b>{kept.profile}</b>, so I stop asking. {#if !kept.own}<span class="why">It is a new profile of your own. Choose it for your next video.</span>{/if}</p>
        {#if kept.undo}<div class="acts"><button class="btn sm" disabled={keeping} onclick={takeBack}>Undo</button></div>{/if}
      {/if}
    </div>
  {/if}
  {#if strategy?.unfit.length}<div class="msg"><p>Not in the storyboard you see now: {strategy.unfit.join('; ')}.</p></div>{/if}
  {#if s.board?.refused}<div role="alert">{s.board.refused}</div>{/if}
{/snippet}

{#snippet question()}
  {#if target}
    {#key target.id}
      <div class="msg enter" role="group" aria-label={target.label} data-question data-testid="agent-question" tabindex="-1">
        <small>Optional, {answered + 1} of {answered + remaining}. {live || s.active ? "I'll keep working." : s.board ? '' : 'A change makes a new version.'}</small>
        {#if offer}
          <p>{offer.about}: “{offer.chosen}”, the same answer in your last {offer.times} videos. Should I always do it like this and stop asking?
            <span class="why">{offer.own ? `It goes into your profile ${offer.name}. You can change it there.` : `The profile you use stays as it is. I make your own from it: ${offer.name}.`}</span></p>
          <div class="acts">
            <button class="btn sm" disabled={keeping} onclick={() => keep(true)}>{YES}</button>
            <button class="btn sm ghost" disabled={keeping} onclick={() => keep(false)}>{NO}</button>
          </div>
        {:else if plan}
          <p>{plan.ask} <span class="why">This changes {plan.depends}.</span></p>
          {#if plan.options.length > 1}<StrategyQuestion b={s.board!} d={plan} disabled={!s.board?.settled} onpick={o => reply(o.label)} />{/if}
        {:else if ask}
          <p>{@render timed(wording(ask))}</p>
          <div class="choices">
            {#each choices(ask) as value}
              <button class="btn sm" onclick={() => answer(value)}>{#if ask.default && option(value, [ask.default])}<Icon name="check" size={14} /><span class="sr-only">Current:</span> {/if}{plain(value)}</button>
            {/each}
          </div>
        {:else if doubt}{@render uncertain(doubt)}{/if}
        {#if !offer}<div class="acts">
          {#if plan && plan.options.length < 2}<button class="btn sm" onclick={() => thread?.writeAnswer(target!.id)}>Write an answer</button>{/if}
          {#if plan}<button class="btn sm" disabled={!s.board?.settled} onclick={() => reply('You decide')}>You decide</button>{/if}
          {#if !plan || plan.options.length > 1}<button class="btn sm ghost" onclick={() => thread?.writeAnswer(target!.id)}>Write another answer</button>{/if}
          {#if plan && s.board?.reopened === plan.id}<button class="btn sm ghost" onclick={() => (s.board!.reopened = null)}>Not now</button>
          {:else if plan && boardAsks.length > 1}<button class="btn sm ghost" disabled={!s.board?.settled} onclick={() => settle('Left the rest to Rushes', strategy!.rest)}>Decide the rest for me</button>{/if}
        </div>{/if}
      </div>
    {/key}
  {/if}
{/snippet}

{#snippet current()}
  {#if nowLine}
    <!-- the footer's status line is the one that is read out -->
    <div class="now" data-testid="agent-now" title="{nowLine.text}{nowLine.detail ? ' · ' + nowLine.detail : ''}">
      {#if nowLine.waiting}<Icon name="pause" size={14} />{:else}<i class="pulse" aria-hidden="true"></i>{/if}
      <p><b>{nowLine.text}</b>{#if nowLine.detail}<span>{nowLine.detail}</span>{/if}</p>
    </div>
  {/if}
{/snippet}

<svelte:window onpointerdown={e => { if (!controls?.contains(e.target as Node)) menu = false; }}
  onkeydown={e => { if (menu && e.key === 'Escape') { e.preventDefault(); menu = false; trigger?.focus(); } }} />

<aside class="agent panel" aria-label="Agent">
  <header>
    {#if !tabbed}<h2>Agent</h2>{/if}
    <div class="controls" bind:this={controls}>
      <button class="btn sm ghost" bind:this={trigger} aria-expanded={menu} aria-label="How often to ask: {modes.find(m => m[0] === autonomy.level)?.[1]}" title="How often to ask" onclick={() => menu = !menu}>{modes.find(m => m[0] === autonomy.level)?.[1]}<Icon name="chevron-down" size={14} /></button>
      <div class="settings popover" hidden={!menu}>
          <fieldset>
            <legend>How often to ask</legend>
            {#each modes as mode}
              <label>
                <input type="radio" name="frequency" aria-label={mode[1]} checked={autonomy.level === mode[0]}
                  disabled={mode[0] === 'hands-on' && !app.caps.signoff} onchange={() => autonomy.set(mode[0])} />
                <span>{mode[1]}<small>{mode[2]}</small></span>
              </label>
            {/each}
          </fieldset>
          {#if app.caps.copilot && !readOnly}<CopilotChoice take={s.take} profile={s.profile} bind:level={copilot} />{/if}
      </div>
      {#if onclose}<button class="btn icon ghost close" aria-label="Close" onclick={onclose}><Icon name="x" /></button>{/if}
    </div>
  </header>

  {#if autonomy.lowered && !readOnly}
    {@const mine = autonomy.lowered}
    <!-- a profile that asks less than its person usually wants never does so quietly -->
    <div class="starts" data-testid="agent-level"><p>{startsLower(autonomy.level, mine)}</p><button class="btn sm" onclick={() => autonomy.set(mine)}>Work {mine}</button><button class="btn sm ghost" onclick={() => autonomy.set(autonomy.level)}>Fine</button></div>
  {/if}
  {#if app.route.view !== 'run'}{@render current()}{/if}
  <ThreadPanel bind:this={thread} {s} {readOnly} take={s.take} profile={s.profile} active={live || !!s.active} onrun={() => s.refresh()}
    items={rows} join={joinRepeats} item={row} {timed} {tail} {filled} {matchTake} {examples} answering={target} {question} bind:text={s.draft} bind:blocking bind:waiting onsent={id => { closed[id] ??= { time: Date.now() / 1000, line: '' }; }} />
</aside>
{#if confirmReject}
  <ConfirmDialog title="Reject {confirmReject.count} {confirmReject.name.toLowerCase()} decisions?" message="This asks the agent to redo all {confirmReject.count} in the next run. You can undo it in Review before saving." confirmLabel="Reject all" cancelLabel="Keep them" destructive onconfirm={() => { const g = confirmReject!; confirmReject = null; rejectGroup(g.id, g.name); }} oncancel={() => (confirmReject = null)} />
{/if}

<style>
  .agent { position: relative; display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  header { flex: none; display: flex; align-items: center; gap: var(--s-4); min-height: var(--w-toolbar); padding: var(--s-3) var(--s-5); border-bottom: 1px solid var(--c-line); }
  header h2 { font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 600; }
  .controls { display: flex; align-items: center; gap: var(--s-3); min-width: 0; margin-left: auto; }
  .starts { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2); padding: var(--s-3) var(--s-5); border-bottom: 1px solid var(--c-line); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .starts p { flex: 1 1 100%; margin: 0; }
  .close { margin-right: calc(-1 * var(--s-2)); }

  /* a decision: what it did, then why, in one breath; the why is quieter */
  .why { color: var(--c-muted); }
  .settings[hidden] { display: none; }
  .settings { display: grid; gap: var(--s-2); position: absolute; top: var(--w-toolbar); inset-inline: var(--s-3); z-index: 5; max-height: calc(100% - var(--w-toolbar)); overflow: auto; padding: var(--s-5); }
  fieldset { border: none; padding: 0; min-width: 0; margin: 0 0 var(--s-4); }
  legend { font-weight: 600; }
  label { display: flex; align-items: center; gap: var(--s-3); min-height: var(--h-touch); padding-block: var(--s-2); cursor: pointer; }
  label small { display: block; color: var(--c-muted); }
  .choices { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s-3); }
  .choices .btn { height: auto; overflow-wrap: anywhere; white-space: normal; padding: var(--s-2); min-height: var(--h-sm); }
  .choices .btn:only-child { grid-column: 1 / -1; }
  .off { color: var(--c-faint); text-decoration: line-through; }
  .sentence { display: flex; gap: var(--s-2); align-items: flex-start; justify-content: space-between; }
  .time { font: inherit; color: var(--c-text); border: 0; background: transparent; padding: 0; text-decoration: underline; cursor: pointer; }
  .play { justify-self: start; padding-inline: 0; }
  /* its middle on the middle of the first line of text, whatever its height */
  .dots { align-self: flex-start; margin-block: calc((var(--lh-md) - var(--h-sm)) / 2); }
  .cand video { grid-column: 1 / -1; }
  .facts { display: flex; flex-direction: column; gap: var(--s-1); margin: 0; padding: 0; list-style: none; color: var(--c-muted); font-size: var(--fs-sm); }

  .moment { display: flex; align-items: center; gap: var(--s-3); min-height: var(--h-touch); padding: 0; border: 0; background: transparent; color: var(--c-text); text-align: left; cursor: pointer; }
  .moment img { width: 30%; aspect-ratio: 16 / 9; border-radius: var(--r-sm); object-fit: cover; }
  .preview, video { width: 100%; aspect-ratio: 16 / 9; max-height: 30dvh; object-fit: contain; border-radius: var(--r-sm); }
  .moment:hover { text-decoration: underline; }

  /* a quiet line that opens: routine choices, finished steps */
  .fold { gap: var(--s-2); }
  .foldline { display: inline-flex; align-items: center; gap: var(--s-3); align-self: flex-start; min-height: var(--h-xs); padding: 0; border: 0; background: transparent; color: var(--c-muted); font-size: var(--fs-sm); text-align: left; cursor: pointer; }
  .fold .foldline :global(svg:first-child) { color: var(--c-success); }
  .foldline:hover, .foldline[aria-expanded='true'] { color: var(--c-text); }
  .folded { display: flex; flex-direction: column; gap: var(--s-5); margin: var(--s-2) 0 0 7px; padding: var(--s-2) 0 var(--s-2) var(--s-5); border-left: 1px solid var(--c-line); }
  dl.folded { gap: var(--s-4); }
  dt { display: flex; justify-content: space-between; gap: var(--s-4); font-weight: 500; }
  dt small { flex: none; color: var(--c-muted); font-weight: 400; }
  dd small { display: block; }
  dd { margin: 0; overflow-wrap: anywhere; }
  dd .btn { margin-left: calc(-1 * var(--s-4)); }
  .steps { margin-top: var(--s-2); gap: var(--s-2); list-style: none; color: var(--c-muted); font-size: var(--fs-sm); }
  .steps li { display: flex; justify-content: space-between; gap: var(--s-4); }
  .steps .num { color: var(--c-faint); }

  .cand { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s-2) var(--s-5); padding: var(--s-4) 0; border-top: 1px solid var(--c-line); }
  .cand:last-child { padding-bottom: 0; }
  .cand img { grid-column: 1 / -1; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: var(--r-sm); }
  .cand .what { display: grid; gap: var(--s-2); min-width: 0; }
  .now { flex: none; display: flex; align-items: center; gap: var(--s-4); padding: var(--s-3) var(--s-5); border-bottom: 1px solid var(--c-line); color: var(--c-muted); font-size: var(--fs-md); }
  .now p { min-height: calc(2 * var(--lh-md)); }
  .now span { display: block; color: var(--c-muted); }
  .now b { color: var(--c-text); font-weight: 500; }
  .now :global(svg) { flex: none; }
  .pulse { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--c-text); animation: pulse 1.6s ease-in-out infinite; }
  @media (prefers-reduced-motion: reduce) { .pulse { animation: none; } }
  @media (pointer: coarse) { .dots { min-width: var(--h-touch); min-height: var(--h-touch); margin-block: calc((var(--lh-md) - var(--h-touch)) / 2); }
    /* 44 px to touch, without a gap in the sentence */
    .time { min-width: var(--h-touch); min-height: var(--h-touch); margin: calc((1lh - var(--h-touch)) / 2) -8px; }
    .foldline, .choices .btn, .controls .btn { min-height: var(--h-touch); } }
</style>
