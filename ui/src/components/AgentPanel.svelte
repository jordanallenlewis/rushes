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
  import { plainStage } from '../lib/remedies';
  import type { Candidate, Decided, Uncertain } from '../lib/agentModel';
  import { confidenceWord } from '../lib/decisionGroups';
  import { seek } from '../lib/seek.svelte';
  import type { Operation } from '../lib/editLog';
  import Icon from './Icon.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import ThreadPanel from './ThreadPanel.svelte';
  import CopilotChoice from './CopilotChoice.svelte';
  import CopilotPanel from './CopilotPanel.svelte';
  import HealthLine from './HealthLine.svelte';
  import { vote } from '../lib/reviewModel';
  import { DECISION_ID } from '../lib/changes';
  import { boardQuestions } from '../lib/boardQuestions';
  import { autonomy } from '../lib/autonomy.svelte';
  import { candidateLabel, consideringLine, decisionQuestion, questionLabel, used, decisionRows, plain, routineLine, shouldAsk, spoken, unsure, type Answering, type DecisionUpdate, type DecisionRow } from '../lib/conversation';

  let { s, summary, readOnly = false, onclose, tabbed = false, copilot = $bindable('off'), hasQuestion = $bindable(false) }: {
    s: Session; summary: RunSummary; readOnly?: boolean; onclose?: () => void; tabbed?: boolean; copilot?: CopilotLevel; hasQuestion?: boolean;
  } = $props();
  let menu = $state(false);
  let controls = $state<HTMLDivElement>();
  let trigger = $state<HTMLButtonElement>();
  let saving = $state(false);
  let undone = $state(false);
  let updates = $state<Record<string, DecisionUpdate>>({});
  let answeredAt = $state<Record<string, number>>({});
  let expanded = $state('');
  let unavailable = $state(false);
  let open = $state<string[]>([]);
  let touched = $state<string | null>(null);
  let thread = $state<ReturnType<typeof ThreadPanel>>();

  const a = $derived(s.agent);
  const r = $derived(s.run);
  const runId = $derived(a.run);
  $effect(() => {
    const run = runId;
    untrack(() => {
      for (const id of Object.keys(updates)) if (!id.startsWith((run ?? '') + '/')) delete updates[id];
      expanded = '';
      answeredAt = {};
      open = [];
    });
  });
  // Now comes from the same run state as the status strip, so the two can never disagree. The agent's own `now`/`next`
  // events are not used here: they are recorded narration and can lag the pipeline.
  const lead = $derived(leadStage(r, s.lastSecs));
  const live = $derived(summary.kind === 'running' || summary.kind === 'starting' || summary.kind === 'paused');
  const canWrite = $derived(!readOnly && !!app.caps.feedback && s.fbAvailable !== false);
  const asking = $derived(!summary.needsYou && !readOnly && autonomy.level !== 'hands-off');
  const plans = $derived(s.board ? boardQuestions(s.board) : []);
  const boardAsks = $derived(plans.filter(q => asking && shouldAsk(autonomy.level, q.important) && !s.board?.replies[q.id] && !given(q.id)));
  const questions = $derived(a.uncertain.filter(q => !s.board && asking && canWrite && shouldAsk(autonomy.level, !q.assumption) && !given(q.id)));
  const decisions = $derived(a.decisions.filter(d => !s.board && unsure(d) && (asking || outcome(d))).reverse());
  const doubts = $derived(decisions.filter(d => asking && !outcome(d)));
  const more = $derived(boardAsks.length + questions.length + doubts.length - 1);
  const plan = $derived(boardAsks[0]);
  const ask = $derived(questions[0]);
  const doubt = $derived(doubts[0]);
  const target = $derived.by((): Answering | null => {
    if (plan) return { id: plan.id, label: plan.label, send: text => reply(text) };
    if (ask) return { id: ask.id, label: questionLabel(ask), send: text => answer(ask.id, text) };
    if (doubt) return { id: key(doubt), label: decisionQuestion(doubt).label, point: reference(doubt), send: text => decide(doubt, text) };
    return null;
  });
  const finished = $derived(r.order.filter(k => r.stages[k]?.status === 'done'));
  const notices = $derived(s.board ? [] : r.notices);
  function activity(name: string) { return headline(name).startsWith('Running ') ? 'Working on the edit' : headline(name); }

  // Current and next steps stay beside the box.
  const lower = (t: string) => (/^[A-Z][a-z]/.test(t) ? t[0].toLowerCase() + t.slice(1) : t);
  const nowLine = $derived.by((): { text: string; detail: string; waiting: boolean } | null => {
    if (summary.needsYou) return { text: 'Waiting for you', detail: `Sign off the ${summary.needsYou.group} to continue.`, waiting: true };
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
    | { key: string; time: number; kind: 'outcome'; decision: Decided }
    | { key: string; time: number; kind: 'choice'; choice: Uncertain }
    | { key: string; time: number; kind: 'resolved'; text: string }
    | { key: string; time: number; kind: 'notes'; notices: RunView['notices'] }
    | { key: string; time: number; kind: 'op'; op: Operation & { set: unknown[]; say: string } };
  const ops = $derived((s.board?.operations ?? []).filter((op): op is Operation & { set: { entry: string }[]; say: string } =>
    'set' in op && !!op.say && op.set.some(c => /^(beats\/|order\/|title$)/.test(c.entry))));
  const rows = $derived<Row[]>([
    ...(finished.length ? [{ key: 'steps', time: r.started ?? 0, kind: 'steps' as const }] : []),
    ...decisionRows(a.decisions.filter(d => !decisions.includes(d))),
    ...decisions.filter(outcome).map(d => ({ key: 'outcome-' + d.id, time: answeredAt[key(d)] ?? d.t, kind: 'outcome' as const, decision: d })),
    ...a.uncertain.filter(u => !questions.includes(u)).map(u => ({ key: 'choice-' + u.id, time: answeredAt[u.id] ?? u.t, kind: 'choice' as const, choice: u })),
    ...a.resolved.map((u, i) => ({ key: 'resolved-' + i, time: u.t, kind: 'resolved' as const, text: plain(u.question + ' ' + u.answer) })),
    ...(notices.length ? [{ key: 'notes', time: notices.at(-1)!.t, kind: 'notes' as const, notices }] : []),
    ...ops.map((op) => ({ key: 'op-' + op.op, time: Date.parse(op.at) / 1000 || 0, kind: 'op' as const, op })),
  ]);
  const filled = $derived(!!a.considering || !!a.resolved.length || !!a.uncertain.length || !!decisions.length || !!s.board?.now);
  const examples = $derived(summary.needsYou || a.considering || decisions.length ? [] : s.board ? ['Why this order?', 'Which part is weakest?', 'What is missing?'] : ['What did you leave out?', 'Make the opening shorter', 'Bigger captions']);

  function pick(id: string, c: Candidate) {
    if (!canWrite) return app.toast('info', 'Choose a writable profile to pick an option.');
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((x) => x.id !== id), { id, value: { pick: c.id }, label: `use ${candidateLabel(c.label)}` }] }));
    app.toast('ok', `Asked the agent to use ${candidateLabel(c.label)}. Save feedback to send it.`);
  }
  function answer(id: string, value: string | null) {
    undone = false;
    answeredAt[id] = Date.now() / 1000;
    if (!canWrite) return app.toast('info', 'Choose a writable profile to answer.');
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((x) => x.id !== id), { id, answer: true, label: value ? `answer: ${value}` : 'let the agent decide' }] }));
  }
  function rejectGroup(id: string, name: string) {
    if (!canWrite) return app.toast('info', 'Choose a writable profile to reject decisions.');
    const changeId = `agent-group:${id}`;
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((x) => x.id !== changeId), { id: changeId, value: { reject: id }, label: `reject: ${name}` }] }));
    app.toast('ok', `Marked ${name} for a change. Save feedback to send it.`);
  }
  function show(t: number | undefined) { if (t != null) { s.point = { at: t }; if (s.review) s.review.seek(t); else seek.request(t); } }
  /** Change: the box gets the moment as its reference and the caret, so the person says what it should be instead. */
  function change(d: Decided) {
    s.point = { at: d.video_t ?? 0, ...(d.decision ? { id: d.decision } : {}), label: d.video_t != null ? fmtTime(d.video_t) : plain(d.choice).slice(0, 36) };
    thread?.focus();
  }
  export function reveal(focus = false) { thread?.reveal(focus); }
  export function hide() { expanded = ''; menu = false; }
  function given(id: string) { return s.changes.find(c => c.id === id && c.answer); }
  function reply(value: string) {
    if (!s.board || !plan) return;
    const { id } = plan;
    if (plan.choose && (plan.options.includes(value) || plan.id === 'title')) {
      plan.choose(value);
      s.board.replies[id] = value;
    } else answer(plan.id, value);
  }
  async function save() {
    saving = true;
    if (await s.saveFeedback()) { undone = false; app.toast('ok', 'Feedback saved'); }
    saving = false;
  }
  function key(d: Decided) { return `${a.run ?? ''}/${d.id}`; }
  function reference(d: Decided) {
    const id = d.decision;
    return { at: d.video_t ?? 0, ...(id && DECISION_ID.test(id) ? { id } : {}) };
  }
  function stable(d: Decided) { return d.decision && DECISION_ID.test(d.decision) && canWrite ? d.decision : null; }
  function outcome(d: Decided) {
    const id = stable(d);
    const name = decisionQuestion(d).label;
    if (updates[key(d)]) return updates[key(d)].text;
    if (s.kept.includes(key(d))) return `${name} kept for this session.`;
    if (given(key(d))) return answered(given(key(d))!.label);
    if (id && s.fb.votes[id]) return s.fb.votes[id].action === 'approve' ? `${name} kept.` : 'I marked it for removal. Choose Apply in Review to remove it.';
    return '';
  }
  function decide(d: Decided, value: string) {
    undone = false;
    answeredAt[key(d)] = Date.now() / 1000;
    const q = decisionQuestion(d);
    const keep = [q.keep.toLowerCase(), 'yes', 'keep', 'keep it'].includes(value.toLowerCase().replace(/[.!]$/, ''));
    const remove = [q.remove.toLowerCase(), 'no', 'remove', 'remove it'].includes(value.toLowerCase().replace(/[.!]$/, ''));
    const id = stable(d);
    if (keep && !id) { s.kept.push(key(d)); return; }
    if (remove && q.skipped) {
      answer(key(d), `${q.remove}${d.video_t != null ? ' at ' + fmtTime(d.video_t) : ''}`);
    } else if (id && (keep || (remove && (s.review || !app.caps.thread)))) {
      const rev = s.review?.list.find(x => x.id === id)?.rev ?? '';
      s.edit((fb, changes) => ({ fb: vote(fb, { id, rev }, keep ? 'approve' : 'reject'), changes }));
    } else if (remove && app.caps.thread && !s.review) {
      const words = !id ? q.remove : id.startsWith('removed:') ? 'Put this back' : 'Remove this';
      thread?.request(key(d), words, reference(d));
    } else answer(key(d), `${q.label} — ${value}`);
  }
  function undo(d: Decided) {
    const id = stable(d);
    if (updates[key(d)]) thread?.undo(key(d));
    else if (given(key(d))) drop(key(d));
    else if (id && s.fb.votes[id]) {
      undone = !s.fb.dirty;
      s.edit((fb, changes) => ({ fb: vote(fb, { id, rev: '' }, fb.votes[id].action), changes }));
    }
    else s.kept = s.kept.filter(k => k !== key(d));
  }
  async function advance() {
    const here = document.activeElement;
    await tick();
    if (here && !here.isConnected) thread?.reveal(true);
  }
  function drop(id: string) {
    undone = !s.fb.dirty;
    s.edit((fb, changes) => ({ fb, changes: changes.filter(c => c.id !== id) }));
  }
  async function inspect(d: Decided) {
    if (!onclose) {
      const point = s.point;
      show(d.video_t);
      s.point = point;
      return;
    }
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
  const answered = (label: string) => label === 'let the agent decide' ? 'You left it to me.' : `You answered “${label.replace(/^answer: /, '')}”.`;
  const modes = [
    ['hands-off', 'Hands-off', 'Use my choices and skip sign-off.'],
    ['guided', 'Guided', 'Ask about important choices while I keep working.'],
    ['hands-on', 'Hands-on', 'Ask about every choice and wait for sign-off before making the final video.'],
  ] as const;
</script>

{#snippet details(d: Decided)}
  {@const sure = confidenceWord(d.confidence)}
  <div class="facts">
    {#if sure.word}<p>How sure: {sure.word.toLowerCase()}, {sure.pct}%</p>{/if}
    {#if d.rejected.length}<p>Instead of: {d.rejected.map((x) => x.label + (x.why ? ` (${x.why})` : '')).join('; ')}</p>{/if}
    <p>{d.stage ? plainStage(d.stage).replace(/^the /, '') : ''}{ago(d.t) ? ` · ${ago(d.t)} into the run` : ''}{d.video_t != null ? ` · at ${fmtTime(d.video_t)} in the video` : ''}</p>
    <p class="mono">{d.raw || d.choice}</p>
    {#if d.why}<p>{d.why}</p>{/if}
  </div>
{/snippet}

{#snippet disclosure(d: Decided)}
  <button class="btn sm ghost" aria-label="Details: {spoken(d).did}" aria-expanded={open.includes(d.id)} onclick={() => toggle(d.id)}>
    Details<Icon name={open.includes(d.id) ? 'chevron-down' : 'chevron-right'} size={12} />
  </button>
{/snippet}

{#snippet said(d: Decided)}
  {@const words = spoken(d)}
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div class="msg said enter" class:touched={touched === d.id} data-testid="agent-decision" onpointerdown={(e) => { if (e.pointerType === 'touch') touched = d.id; }}>
    <!-- the space is a value: Svelte drops whitespace at the edge of a block -->
    <p>{words.did}{words.why ? ' ' : ''}{#if words.why}<span class="why">{words.why}</span>{/if}</p>
    <div class="acts hover">
      {#if d.video_t != null && !s.board}<button class="btn sm ghost" onclick={() => show(d.video_t)}>Show me</button>{/if}
      {#if !readOnly}<button class="btn sm ghost" onclick={() => change(d)}>Change</button>{/if}
      {@render disclosure(d)}
    </div>
    {#if open.includes(d.id)}{@render details(d)}{/if}
  </div>
{/snippet}

{#snippet feedback()}
  {#if s.fb.dirty}
    <button class="btn sm" disabled={saving || s.review?.saving} onclick={save}>Save feedback</button>
  {:else}<small>Feedback saved.</small>{/if}
{/snippet}

{#snippet result(id: string, label: string)}
  <div class="msg">
    <p><b>{label}</b> · {answered(given(id)!.label)}</p>
    <div class="acts">{@render feedback()}<button class="btn sm ghost" data-outcome-undo onclick={() => { void advance(); drop(id); }}>Undo</button></div>
  </div>
{/snippet}

{#snippet uncertain(d: Decided)}
  {@const q = decisionQuestion(d)}
  {@const update = updates[key(d)]}
  <div class="msg" data-testid="agent-decision">
    <p>{q.context ? q.context + ' ' : ''}{q.ask}</p>
    {#if outcome(d)}
      <div class="acts">
        <span>{outcome(d)}</span>
        {#if !update && !s.kept.includes(key(d))}{@render feedback()}{/if}
        <button class="btn sm" data-outcome-undo disabled={update?.busy} onclick={() => { void advance(); undo(d); }}>Undo</button>
      </div>
    {:else}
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
        <button class="btn sm" onclick={() => { void advance(); decide(d, q.keep); }}>{q.keep}</button>
        <button class="btn sm" onclick={() => { void advance(); decide(d, q.remove); }}>{q.remove}</button>
      </div>
    {/if}
    <div class="acts">{@render disclosure(d)}</div>
    {#if open.includes(d.id)}{@render details(d)}{/if}
  </div>
{/snippet}

{#snippet row(item: Row)}
  {#if item.kind === 'decision'}{@render said(item.decision)}
  {:else if item.kind === 'resolved'}<div class="msg"><p>{item.text}</p></div>
  {:else if item.kind === 'outcome'}{@render uncertain(item.decision)}
  {:else if item.kind === 'choice'}
    {@const u = item.choice}
    {#if given(u.id)}{@render result(u.id, questionLabel(u))}
    {:else if used(u)}<div class="msg"><p>{used(u)}</p></div>{/if}
  {:else if item.kind === 'routine'}
    <div class="msg fold enter">
      <button class="foldline" aria-expanded={open.includes(item.key)} onclick={() => toggle(item.key)}><Icon name="check" size={14} />{routineLine(item.group, item.items.length)}</button>
      {#if open.includes(item.key)}
        <div class="folded">
          {#each item.items as d (d.id)}{@render said(d)}{/each}
          {#if !readOnly}<div class="acts"><button class="btn sm ghost" onclick={() => (confirmReject = { id: item.group.id, name: item.group.name, count: item.items.length })}>Reject all</button></div>{/if}
        </div>
      {/if}
    </div>
  {:else if item.kind === 'steps'}
    <div class="msg fold enter">
      <button class="foldline" aria-expanded={open.includes('steps')} onclick={() => toggle('steps')}><Icon name="check" size={14} />Finished {finished.length} editing steps</button>
      {#if open.includes('steps')}
        <ul class="folded steps">{#each finished as name}<li>{activity(name)}<span class="num">{r.stages[name].cache === 'hit' ? 'Reused' : fmtTime(r.stages[name].secs ?? 0)}</span></li>{/each}</ul>
      {/if}
    </div>
  {:else if item.kind === 'notes'}<HealthLine notices={item.notices} />
  {:else if item.kind === 'op'}
    {@const off = s.board?.state.undone.includes(item.op.op)}
    {@const lines = item.op.say.split('\n')}
    {#if lines.length > 1}<div class="msg you">{lines.slice(0, -1).join('\n')}</div>{/if}
    <div class="msg enter"><p class:off>{lines.at(-1)}.</p>
      <div class="acts"><button class="btn sm" disabled={readOnly} onclick={() => off ? s.board?.putBack(item.op.op) : s.board?.undo(item.op.op)}>{off ? 'Put back' : 'Undo'}</button></div>
    </div>
  {/if}
{/snippet}

{#snippet tail()}
  {#if app.caps.copilot && !s.active && s.review}
    <CopilotPanel take={s.take} profile={s.profile} list={s.review.list} seek={s.review.seek} bind:hasCopilot={s.hasCopilot}
      readOnly={readOnly || !app.caps.feedback || s.fb.dirty || s.review.saving} />
  {/if}
  {#if a.considering && !target}
    {@const c = a.considering}
    <section class="msg enter" aria-label="Deciding between">
      <p>{consideringLine(c.question)}</p>
      <div class="cands">
        {#each c.candidates as cand (cand.id)}
          <div class="cand">
            {#if preview(cand.preview)}<img src={preview(cand.preview)} alt="" />{/if}
            <div class="what">
              <b>{candidateLabel(cand.label)}</b>
              {#if cand.score != null}<span class="meter" role="meter" aria-label="Score of {candidateLabel(cand.label)}" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(cand.score * 100)}><i style="width:{Math.round(cand.score * 100)}%"></i></span>{/if}
              {#if cand.evidence}<small>{plain(cand.evidence)}</small>{/if}
            </div>
            <button class="btn" aria-label="Pick this: {candidateLabel(cand.label)}" onclick={() => pick(c.id, cand)}>Pick this</button>
          </div>
        {/each}
      </div>
      {#if c.criteria.length || c.question !== consideringLine(c.question)}
        <details class="more"><summary>Details <Icon name="chevron-down" size={12} /></summary><p>{c.question} {c.criteria.join(', ')}</p></details>
      {/if}
    </section>
  {/if}
  {#each plans as p}
    {#if given(p.id)}{@render result(p.id, p.label)}
    {:else if s.board?.replies[p.id]}<div class="msg"><p>You chose “{s.board.replies[p.id]}”.</p></div>
    {:else if !boardAsks.includes(p) && p.fallback}<div class="msg"><p>{p.fallback}</p></div>{/if}
  {/each}
  {#if undone && s.fb.dirty}<div class="msg"><div class="acts">Undo pending. {@render feedback()}</div></div>{/if}
  {#if s.board?.refused}<div role="alert">{s.board.refused}</div>{/if}
{/snippet}

{#snippet question()}
  {#if target}
    {#key target.id}
      <div class="msg ask enter" role="group" aria-label={target.label} data-question data-testid="agent-question" tabindex="-1">
        {#if plan}
          <p>{plan.ask}</p>
          <div class="choices">{#each plan.options as option}<button class="btn sm" onclick={() => { void advance(); reply(option); }}>{option}</button>{/each}</div>
        {:else if ask}
          <p>{used(ask) ? `${used(ask)} ${questionLabel(ask) === 'Captions' ? 'Want to change that?' : plain(ask.question)}` : plain(ask.question)}</p>
          <div class="choices">
            {#if used(ask)}<button class="btn sm" onclick={() => { void advance(); answer(ask.id, null); }}>Keep it</button>{/if}
            {#each ask.options.filter(o => o !== ask.default) as o}<button class="btn sm" onclick={() => { void advance(); answer(ask.id, o); }}>{plain(o)}</button>{/each}
            {#if !used(ask)}<button class="btn sm ghost" onclick={() => { void advance(); answer(ask.id, null); }}>You decide</button>{/if}
          </div>
        {:else if doubt}{@render uncertain(doubt)}{/if}
        {#if more > 0}<small>{more} more {more === 1 ? 'question' : 'questions'} after this</small>{/if}
      </div>
    {/key}
  {/if}
{/snippet}

{#snippet current()}
  {#if nowLine}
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

  <ThreadPanel bind:this={thread} {s} {readOnly} take={s.take} profile={s.profile} active={live || !!s.active} onrun={() => s.refresh()}
    items={rows} item={row} {tail} {filled} {current} {examples} answering={target} {question} bind:text={s.draft} bind:hasQuestion bind:updates />
</aside>
{#if confirmReject}
  <ConfirmDialog title="Reject {confirmReject.count} {confirmReject.name.toLowerCase()} decisions?" message="This asks the agent to redo all {confirmReject.count} in the next run. You can undo it in Review before saving." confirmLabel="Reject all" cancelLabel="Keep them" destructive onconfirm={() => { const g = confirmReject!; confirmReject = null; rejectGroup(g.id, g.name); }} oncancel={() => (confirmReject = null)} />
{/if}

<style>
  .agent { position: relative; display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  header { flex: none; display: flex; align-items: center; gap: var(--s-4); min-height: var(--w-toolbar); padding: var(--s-3) var(--s-5); border-bottom: 1px solid var(--c-line); }
  header h2 { font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 600; }
  .controls { display: flex; align-items: center; gap: var(--s-3); min-width: 0; margin-left: auto; }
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
  .ask .acts p { flex: 1 1 8em; }
  .said { position: relative; }
  .off { color: var(--c-faint); text-decoration: line-through; }
  /* a sure choice offers Show me and Change only on hover, focus or touch: a small bar over its top right corner */
  .acts.hover { position: absolute; z-index: 2; top: calc(-1 * var(--s-5)); right: 0; padding: var(--s-1); border-radius: var(--r-sm); background: var(--c-raised); box-shadow: var(--e-pop); opacity: 0; pointer-events: none; transition: opacity var(--m-fast) var(--ease); }
  .said:hover > .acts.hover, .said:focus-within > .acts.hover, .said.touched > .acts.hover { opacity: 1; pointer-events: auto; }
  .facts { display: flex; flex-direction: column; gap: var(--s-1); margin: 0; padding: 0; list-style: none; color: var(--c-muted); font-size: var(--fs-sm); }
  .facts .mono { color: var(--c-faint); word-break: break-all; }

  .moment { display: flex; align-items: center; gap: var(--s-3); min-height: var(--h-touch); padding: 0; border: 0; background: transparent; color: var(--c-text); text-align: left; cursor: pointer; }
  .moment img { width: 30%; aspect-ratio: 16 / 9; border-radius: var(--r-sm); object-fit: cover; }
  .preview, video { width: 100%; aspect-ratio: 16 / 9; max-height: 30dvh; object-fit: contain; border-radius: var(--r-sm); }
  .moment:hover { text-decoration: underline; }

  /* a quiet line that opens: routine choices, finished steps */
  .fold { gap: var(--s-2); }
  .foldline { display: inline-flex; align-items: center; gap: var(--s-3); align-self: flex-start; min-height: var(--h-xs); padding: 0; border: 0; background: transparent; color: var(--c-muted); font-size: var(--fs-sm); text-align: left; cursor: pointer; }
  .foldline :global(svg) { color: var(--c-success); }
  .foldline:hover, .foldline[aria-expanded='true'] { color: var(--c-text); }
  .folded { display: flex; flex-direction: column; gap: var(--s-5); margin: var(--s-2) 0 0 7px; padding: var(--s-2) 0 var(--s-2) var(--s-5); border-left: 1px solid var(--c-line); }
  .steps { margin-top: var(--s-2); gap: var(--s-2); list-style: none; color: var(--c-muted); font-size: var(--fs-sm); }
  .steps li { display: flex; justify-content: space-between; gap: var(--s-4); }
  .steps .num { color: var(--c-faint); }

  /* the choice being weighed: one row per candidate, its score as a bar */
  .cands { display: grid; }
  .cand { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s-2) var(--s-5); padding: var(--s-4) 0; border-top: 1px solid var(--c-line); }
  .cand:last-child { padding-bottom: 0; }
  .cand img { grid-column: 1 / -1; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: var(--r-sm); }
  .cand .what { display: grid; gap: var(--s-2); min-width: 0; }
  .meter { display: block; height: 4px; border-radius: var(--r-xs); background: var(--c-line); overflow: hidden; }
  .meter i { display: block; height: 100%; background: var(--c-text); }

  /* what runs now, one line right above the box */
  .now { flex: none; display: flex; align-items: center; gap: var(--s-4); margin: 0 var(--s-5); padding: var(--s-3) 0 0; color: var(--c-muted); font-size: var(--fs-md); }
  .now span { display: block; color: var(--c-muted); }
  .now b { color: var(--c-text); font-weight: 500; }
  .now :global(svg) { flex: none; }
  .pulse { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--c-text); animation: pulse 1.6s ease-in-out infinite; }
  @media (pointer: coarse) { .foldline, .choices .btn, .controls .btn { min-height: var(--h-touch); } }
</style>
