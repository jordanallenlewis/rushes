<script lang="ts">
  // The agent, in one conversation: what it does now, what it decided and why (one short message each, in its own
  // words), what it is not sure about, what it asks, and a box to talk to it. Routine choices fold into one quiet line;
  // only an unsure choice asks for a look, inside its own message. Most important first, few things at once.
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import { headline, fmtTime, leadStage, type RunView } from '../lib/runModel';
  import type { RunSummary } from '../lib/runState';
  import { plainStage } from '../lib/remedies';
  import type { Candidate, Decided } from '../lib/agentModel';
  import { confidenceWord } from '../lib/decisionGroups';
  import { seek } from '../lib/seek.svelte';
  import type { Operation } from '../lib/editLog';
  import Icon from './Icon.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import ThreadPanel from './ThreadPanel.svelte';
  import CopilotChoice from './CopilotChoice.svelte';
  import CopilotPanel from './CopilotPanel.svelte';
  import HealthLine from './HealthLine.svelte';
  import Select from './Select.svelte';
  import Strategy from './Strategy.svelte';
  import { autonomy, type Autonomy } from '../lib/autonomy.svelte';
  import { decisionRows, plain, routineLine, shouldAsk, spoken, unsure, type Answering, type DecisionRow } from '../lib/conversation';

  let { s, summary, readOnly = false, onclose }: { s: Session; summary: RunSummary; readOnly?: boolean; onclose?: () => void } = $props();
  let accepted = $state<string[]>([]);
  let open = $state<string[]>([]);
  let touched = $state<string | null>(null);
  let own = $state<Answering | null>(null);
  let thread = $state<ReturnType<typeof ThreadPanel>>();

  const a = $derived(s.agent);
  const r = $derived(s.run);
  // Now comes from the same run state as the status strip, so the two can never disagree. The agent's own `now`/`next`
  // events are not used here: they are recorded narration and can lag the pipeline.
  const lead = $derived(leadStage(r, s.lastSecs));
  const live = $derived(summary.kind === 'running' || summary.kind === 'starting' || summary.kind === 'paused');
  const waitingNow = $derived(live ? a.waiting : null);
  const questions = $derived(a.uncertain.filter(u => shouldAsk(autonomy.level, !u.assumption)));
  const automatic = $derived(a.uncertain.filter(u => !shouldAsk(autonomy.level, !u.assumption)));
  const finished = $derived(r.order.filter(k => r.stages[k]?.status === 'done'));
  const notices = $derived(s.board ? [] : r.notices);
  function activity(name: string) { return headline(name).startsWith('Running ') ? 'Working on the edit' : headline(name); }
  const canWrite = $derived(!readOnly && app.caps.feedback);
  $effect(() => { const run = a.run; if (run) { accepted = []; open = []; } });

  // ---- the line above the box: what runs now, and the time left ----
  const lower = (t: string) => (/^[A-Z][a-z]/.test(t) ? t[0].toLowerCase() + t.slice(1) : t);
  const nowLine = $derived.by((): { text: string; detail: string; waiting: boolean } | null => {
    if (s.board?.busy) return { text: 'Making the storyboard', detail: '', waiting: false };
    if (waitingNow) return { text: plain(waitingNow.text), detail: waitingNow.on === 'user' ? 'waiting on you' : '', waiting: true };
    if (!live || !lead) return null;
    if (summary.kind === 'paused') return { text: 'Paused', detail: 'finished work is kept', waiting: true };
    const next = r.order.slice(r.order.indexOf(lead.name) + 1).find((n) => r.stages[n]?.status === 'waiting');
    const eta = summary.eta.text && !/^estimating/i.test(summary.eta.text) ? lower(summary.eta.text) : '';
    return { text: activity(lead.name), detail: [eta, next ? `then ${lower(activity(next))}` : ''].filter(Boolean).join(', '), waiting: false };
  });

  // ---- the rows of the log ----
  type Row = DecisionRow
    | { key: string; time: number; kind: 'steps' }
    | { key: string; time: number; kind: 'notes'; notices: RunView['notices'] }
    | { key: string; time: number; kind: 'op'; op: Operation & { set: unknown[]; say: string } };
  const ops = $derived((s.board?.operations ?? []).filter((op): op is Operation & { set: { entry: string }[]; say: string } =>
    'set' in op && !!op.say && op.set.some(c => /^(beats\/|order\/|title$)/.test(c.entry))));
  const rows = $derived<Row[]>([
    ...(finished.length ? [{ key: 'steps', time: r.started ?? 0, kind: 'steps' as const }] : []),
    ...decisionRows(a.decisions),
    ...(notices.length ? [{ key: 'notes', time: notices.at(-1)!.t, kind: 'notes' as const, notices }] : []),
    ...ops.map((op) => ({ key: 'op-' + op.op, time: Date.parse(op.at) / 1000 || 0, kind: 'op' as const, op })),
  ]);
  const filled = $derived(!!a.considering || !!a.resolved.length || !!automatic.length || !!questions.length || !!s.board?.now);
  const examples = $derived(s.board ? ['Why this order?', 'Which part is weakest?', 'What is missing?'] : ['What did you leave out?', 'Make the opening shorter', 'Bigger captions']);

  function pick(id: string, c: Candidate) {
    if (!canWrite) return app.toast('info', 'Choose a writable profile to pick an option.');
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((x) => x.id !== id), { id, value: { pick: c.id }, label: `use ${c.label}` }] }));
    app.toast('ok', `Asked the agent to use ${c.label}. Save feedback to send it.`);
  }
  function answer(id: string, value: string | null) {
    if (!canWrite) return app.toast('info', 'Choose a writable profile to answer.');
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((x) => x.id !== id), { id, value: { answer: value ?? 'default' }, label: value ? `answer: ${value}` : 'let the agent decide' }] }));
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
  function ownWords(target: Answering) { own = target; thread?.focus(); }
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
  /** The other way an unsure choice could go, as a button: "Use the first attempt", "No push-in". */
  function instead(d: Decided): { label: string; say: string } | null {
    const other = d.rejected[0]?.label;
    if (!other) return null;
    return /^no\b/i.test(other) ? { label: other, say: other } : { label: `Use ${lower(other)}`, say: `Use ${lower(other)} instead` };
  }
  const answered = (label: string) => (label === 'let the agent decide' ? 'You left it to me.' : `You answered: ${label.replace(/^answer: /, '')}.`);
</script>

{#snippet details(d: Decided)}
  {@const sure = confidenceWord(d.confidence)}
  <div class="facts">
    {#if sure.word}<p>How sure: {sure.word.toLowerCase()}, {sure.pct}%</p>{/if}
    {#if d.rejected.length}<p>Instead of: {d.rejected.map((x) => x.label + (x.why ? ` (${x.why})` : '')).join('; ')}</p>{/if}
    <p>{d.stage ? plainStage(d.stage).replace(/^the /, '') : ''}{ago(d.t) ? ` · ${ago(d.t)} into the run` : ''}{d.video_t != null ? ` · at ${fmtTime(d.video_t)} in the video` : ''}</p>
    {#if d.raw}<p class="mono">{d.raw}</p>{/if}
  </div>
{/snippet}

{#snippet said(d: Decided)}
  {@const words = spoken({ ...d, choice: plain(d.choice), why: plain(d.why) })}
  {@const doubt = unsure(d)}
  {@const key = 'd-' + d.id}
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div class="msg said enter" class:touched={touched === d.id} data-testid="agent-decision" onpointerdown={(e) => { if (e.pointerType === 'touch') touched = d.id; }}>
    <!-- the spaces are values: Svelte drops whitespace at the edge of a block -->
    <p>{#if doubt}<span class="doubt">Not sure about this one.</span>{/if}{doubt ? ' ' : ''}{words.did}{words.why ? ' ' : ''}{#if words.why}<span class="why">{words.why}</span>{/if}</p>
    {#if doubt && !accepted.includes(d.id)}
      <!-- the storyboard is a sketch: a moment of the rendered video is not a moment of it -->
      {#if d.video_t != null && !s.board}
        {@const frame = frameAt(d.video_t)}
        <button class="moment" onclick={() => show(d.video_t)}>
          {#if frame}<img src={frame} alt="" />{:else}<span class="blank"><Icon name="eye" /></span>{/if}
          <span>The moment at {fmtTime(d.video_t)}<small>{frame ? 'Click to see it' : 'Show it in the picture'}</small></span>
        </button>
      {/if}
      {@const other = instead(d)}
      <div class="acts">
        <button class="btn sm" onclick={() => (accepted = [...accepted, d.id])}>Keep it</button>
        {#if other}<button class="btn sm" disabled={readOnly} onclick={() => thread?.say(other.say, { at: d.video_t ?? 0, ...(d.decision ? { id: d.decision } : {}) }, 'change')}>{other.label}</button>
        {:else}<button class="btn sm" disabled={readOnly} onclick={() => change(d)}>Change it</button>{/if}
        <button class="btn sm ghost" aria-label="Details: {words.did}" aria-expanded={open.includes(key)} onclick={() => toggle(key)}>Details</button>
      </div>
    {:else}
      {#if doubt}<small>You kept it.</small>{/if}
      <div class="acts hover">
        {#if d.video_t != null && !s.board}<button class="btn sm ghost" onclick={() => show(d.video_t)}>Show me</button>{/if}
        {#if !readOnly}<button class="btn sm ghost" onclick={() => change(d)}>Change</button>{/if}
        <button class="btn sm ghost" aria-label="Details: {words.did}" aria-expanded={open.includes(key)} onclick={() => toggle(key)}>Details</button>
      </div>
    {/if}
    {#if open.includes(key)}{@render details(d)}{/if}
  </div>
{/snippet}

{#snippet row(item: Row)}
  {#if item.kind === 'decision'}{@render said(item.decision)}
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
  {#if a.considering}
    {@const c = a.considering}
    <section class="msg enter" aria-label="Deciding between">
      <p>{plain(c.question)}{c.criteria.length ? ' ' : ''}{#if c.criteria.length}<span class="why">I look at {plain(c.criteria.join(', '))}.</span>{/if}</p>
      <div class="cands">
        {#each c.candidates as cand (cand.id)}
          <div class="cand">
            {#if preview(cand.preview)}<img src={preview(cand.preview)} alt="" />{/if}
            <div class="what">
              <b>{plain(cand.label)}</b>
              {#if cand.score != null}<span class="meter" role="meter" aria-label="Score of {cand.label}" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(cand.score * 100)}><i style="width:{Math.round(cand.score * 100)}%"></i></span>{/if}
              {#if cand.evidence}<small>{plain(cand.evidence)}</small>{/if}
            </div>
            <button class="btn" aria-label="Pick this: {cand.label}" onclick={() => pick(c.id, cand)}>Pick this</button>
          </div>
        {/each}
      </div>
    </section>
  {/if}
  {#each a.resolved as u}
    <div class="msg"><p>{plain(u.question)} <span class="why">{plain(u.answer)}</span></p></div>
  {/each}
  {#each automatic as u}
    {@const given = s.changes.find(x => x.id === u.id)}
    <div class="msg"><p>{plain(u.question)} <span class="why">{given ? answered(given.label) : 'I chose ' + plain(u.default || u.options[0] || 'the proposed edit') + '.'}</span></p></div>
  {/each}
  {#if s.board}<Strategy board={s.board} {readOnly} note={answer} onown={ownWords} />{/if}
  {#each questions as u (u.id)}
    {@const given = s.changes.find(x => x.id === u.id)}
    <div class="msg ask enter" data-testid="agent-question">
      <p>{plain(u.question)}</p>
      {#if given}<small>{answered(given.label)} It reaches me when you save in Review.</small>
      {:else if u.default}<small>{u.assumption ? 'For now I assume' : 'If you do not answer, I use'} {plain(u.default)}.</small>{/if}
      <div class="acts">
        {#each u.options as o (o)}<button class="btn sm" onclick={() => answer(u.id, o)}>{plain(o)}</button>{/each}
        <button class="btn sm ghost" onclick={() => answer(u.id, null)}>You decide</button>
        <button class="btn sm ghost" onclick={() => ownWords({ id: u.id, ask: plain(u.question), send: (text) => answer(u.id, text) })}>Something else…</button>
      </div>
    </div>
  {/each}
{/snippet}

{#snippet current()}
  {#if nowLine}
    <div class="now" data-testid="agent-now" title="{nowLine.text}{nowLine.detail ? ' · ' + nowLine.detail : ''}">
      {#if nowLine.waiting}<Icon name="pause" size={14} />{:else}<i class="pulse" aria-hidden="true"></i>{/if}
      <p><b>{nowLine.text}</b>{#if nowLine.detail}<span>{' · ' + nowLine.detail}</span>{/if}</p>
    </div>
  {/if}
{/snippet}

<aside class="agent panel" aria-label="Agent">
  <header>
    <h2>Agent</h2>
    <div class="controls">
      <Select aria-label="How often to ask" title="How often the agent stops to ask you" value={autonomy.level} onchange={e => autonomy.set(e.currentTarget.value as Autonomy)}>
        <option value="hands-off">Hands-off</option>
        <option value="guided">Guided</option>
        <option value="hands-on" disabled={!app.caps.signoff}>Hands-on</option>
      </Select>
      {#if app.caps.copilot && !readOnly && !s.active && !s.board}<CopilotChoice take={s.take} profile={s.profile} compact />{/if}
      {#if onclose}<button class="btn icon ghost close" aria-label="Close" onclick={onclose}><Icon name="x" /></button>{/if}
    </div>
  </header>

  <ThreadPanel bind:this={thread} {s} {readOnly} take={s.take} profile={s.profile} active={live || !!s.active} onrun={() => s.refresh()}
    items={rows} item={row} {tail} {filled} {current} {examples} answering={own} onanswered={() => (own = null)} />
</aside>
{#if confirmReject}
  <ConfirmDialog title="Reject {confirmReject.count} {confirmReject.name.toLowerCase()} decisions?" message="This asks the agent to redo all {confirmReject.count} in the next run. You can undo it in Review before saving." confirmLabel="Reject all" cancelLabel="Keep them" destructive onconfirm={() => { const g = confirmReject!; confirmReject = null; rejectGroup(g.id, g.name); }} oncancel={() => (confirmReject = null)} />
{/if}

<style>
  .agent { display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  header { flex: none; display: flex; align-items: center; gap: var(--s-4); min-height: var(--w-toolbar); padding: var(--s-3) var(--s-5); border-bottom: 1px solid var(--c-line); }
  header h2 { font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 600; }
  .controls { display: flex; align-items: center; gap: var(--s-3); min-width: 0; margin-left: auto; }
  .close { margin-right: calc(-1 * var(--s-2)); }

  /* a decision: what it did, then why, in one breath; the why is quieter */
  .why { color: var(--c-muted); }
  .doubt { color: var(--c-warning); }
  .said { position: relative; }
  .off { color: var(--c-faint); text-decoration: line-through; }
  /* a sure choice offers Show me and Change only on hover, focus or touch: a small bar over its top right corner */
  .acts.hover { position: absolute; z-index: 2; top: calc(-1 * var(--s-5)); right: 0; padding: var(--s-1); border-radius: var(--r-sm); background: var(--c-raised); box-shadow: var(--e-pop); opacity: 0; pointer-events: none; transition: opacity var(--m-fast) var(--ease); }
  .said:hover > .acts.hover, .said:focus-within > .acts.hover, .said.touched > .acts.hover { opacity: 1; pointer-events: auto; }
  .facts { display: flex; flex-direction: column; gap: var(--s-1); margin: 0; padding: 0; list-style: none; color: var(--c-muted); font-size: var(--fs-sm); }
  .facts .mono { color: var(--c-faint); word-break: break-all; }

  /* the small picture of an unsure moment; a click shows it in the big picture */
  .moment { display: grid; grid-template-columns: 104px minmax(0, 1fr); align-items: center; gap: var(--s-4); width: 100%; padding: 0; border: 0; background: transparent; color: var(--c-text); text-align: left; cursor: pointer; }
  .moment img, .moment .blank { width: 104px; aspect-ratio: 16 / 9; border-radius: var(--r-sm); object-fit: cover; }
  .moment .blank { display: grid; place-items: center; background: var(--c-raised); color: var(--c-muted); }
  .moment span { display: flex; flex-direction: column; color: var(--c-muted); font-size: var(--fs-sm); }
  .moment:hover span { color: var(--c-text); }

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
  .now { flex: none; display: flex; align-items: center; gap: var(--s-4); margin: 0 var(--s-5); padding: var(--s-3) 0 0; color: var(--c-muted); font-size: var(--fs-sm); }
  .now p { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .now b { color: var(--c-text); font-weight: 500; }
  .now :global(svg) { flex: none; }
  .pulse { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--c-text); animation: pulse 1.6s ease-in-out infinite; }
  @media (pointer: coarse) { .foldline { min-height: var(--h-touch); } }
</style>
