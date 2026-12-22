<script lang="ts">
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import { headline, fmtTime, leadStage } from '../lib/runModel';
  import type { RunSummary } from '../lib/runState';
  import { plainStage } from '../lib/remedies';
  import type { Candidate } from '../lib/agentModel';
  import { confidenceWord, groupDecisions, groupSummary, worthALook } from '../lib/decisionGroups';
  import { seek } from '../lib/seek.svelte';
  import Icon from './Icon.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import ThreadPanel from './ThreadPanel.svelte';

  // Always visible: what the agent is doing, what is next, what it is preparing, what it is deciding between and
  // why it decided. Fed only by structured events; before the agent emits its own (A6/A7), the pipeline's own
  // events fill Now / Up next, labelled as such. The same view renders a finished run's recorded events (audit).
  // On Review the decision list has its own "Worth a look" filter, so the panel leaves that section out there.
  let { s, summary, worthALookSection = true }: { s: Session; summary: RunSummary; worthALookSection?: boolean } = $props();
  let dismissed = $state<string[]>([]);
  let accepted = $state<string[]>([]);
  let openGroups = $state<string[]>([]);

  const a = $derived(s.agent);
  const r = $derived(s.run);
  // Now and Up next come from the same run state as the status strip, so the two can never disagree. The agent's own
  // `now`/`next` events are not used here: they are recorded narration and can lag the pipeline.
  const lead = $derived(leadStage(r, s.lastSecs));
  const live = $derived(summary.kind === 'running' || summary.kind === 'starting' || summary.kind === 'paused');
  const now = $derived(live && lead ? { text: headline(lead.name), stage: plainStage(lead.name).replace(/^the /, '') } : null);
  const next = $derived(
    live && lead ? r.order.slice(r.order.indexOf(lead.name) + 1).filter((n) => r.stages[n]?.status === 'waiting').slice(0, 3).map((n) => ({ text: headline(n) })) : [],
  );
  // A failed or sign-off-held run already says so in the banner above, so the rail adds no second card.
  const waitingNow = $derived(live ? a.waiting : null);
  const quietQuestions = $derived(summary.kind === 'failed' || summary.kind === 'stopped' || summary.kind === 'done');
  let questionsOpen = $state(false);
  const groups = $derived(groupDecisions(a.decisions));
  const skipped = $derived(groups.find((group) => group.id === 'skipped')?.count ?? 0);
  const shownGroups = $derived(groups.filter((group) => group.id !== 'skipped'));
  const worth = $derived(worthALook(a.decisions).filter((decision) => !dismissed.includes(decision.id)));
  const worthIds = $derived(new Set(worth.map((d) => d.id)));
  const canWrite = $derived(app.caps.feedback);
  $effect(() => { const run = a.run; if (run) { dismissed = []; accepted = []; openGroups = []; } });

  function pick(id: string, c: Candidate) {
    if (!canWrite) return app.toast('info', 'Picking for the agent comes with the feedback step (R3).');
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((x) => x.id !== id), { id, value: { pick: c.id }, label: `use ${c.label}` }] }));
    app.toast('ok', `Asked the agent to use ${c.label}; save feedback to send it.`);
  }
  function answer(id: string, value: string | null) {
    if (!canWrite) return app.toast('info', 'Answering the agent comes with the feedback step (R3).');
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((x) => x.id !== id), { id, value: { answer: value ?? 'default' }, label: value ? `answer: ${value}` : 'let the agent decide' }] }));
  }
  function rejectGroup(id: string, name: string) {
    if (!canWrite) return app.toast('info', 'Rejecting decisions comes with the feedback step (R3).');
    const changeId = `agent-group:${id}`;
    s.edit((fb, changes) => ({ fb, changes: [...changes.filter((x) => x.id !== changeId), { id: changeId, value: { reject: id }, label: `reject: ${name}` }] }));
    app.toast('ok', `Marked ${name} for a change; save feedback to send it.`);
  }
  function show(t: number | undefined) { if (t != null) seek.request(t); }
  let confirmReject = $state<{ id: string; name: string; count: number } | null>(null);
  function toggleGroup(id: string) { openGroups = openGroups.includes(id) ? openGroups.filter((item) => item !== id) : [...openGroups, id]; }
  const preview = (p?: string) => (p ? app.client.preview(s.take, s.profile, p) : null);
  const ago = (t: number) => (r.started ? fmtTime(Math.max(0, t - r.started)) : '');
</script>

{#snippet conf(c: ReturnType<typeof confidenceWord>)}
  {#if c.word}<span class="confidence"><span class="conf-icon" aria-hidden="true">{#if c.badge === 'amber'}<Icon name="warn" size={12} />{:else}<i class:hollow={c.badge === 'hollow'}></i>{/if}</span>{c.word} {c.pct}%</span>{/if}
{/snippet}

<aside class="agent panel" aria-label="Agent">
  <header>
    <span class="av" aria-hidden="true"><Icon name="bot" size={18} /></span>
    <div><h2>Agent</h2><p>{a.seen ? (r.ended ? 'recorded run' : 'live') : r.run ? 'pipeline view' : s.active ? 'starting' : 'idle'}</p></div>
  </header>

  <div class="scroll">
    {#if waitingNow || now || summary.kind === 'idle'}
    <section>
      <h3 class="label">Now</h3>
      {#if waitingNow}
        <div class="now wait enter" data-testid="agent-now"><Icon name="pause" size={14} /><div><b>{waitingNow.text}</b><span class="st">waiting on {waitingNow.on}</span></div></div>
      {:else if now}
        <div class="now enter" data-testid="agent-now"><i class="pulse" aria-hidden="true"></i><div><b>{now.text}</b>{#if now.stage}<span class="st">{now.stage}</span>{/if}</div></div>
      {:else}
        <p class="quiet">Waiting for a run.</p>
      {/if}
    </section>
    {/if}

    {#if worth.length && worthALookSection}
      <section aria-label="Worth a look">
        <h3 class="label">Worth a look</h3>
        <ol class="worth">
          {#each worth as d (d.id)}
            {@const confidence = confidenceWord(d.confidence)}
            <li>
              <b>{d.choice}</b>
              {@render conf(confidence)}
              <p>{d.why}</p>
              <div class="item-actions"><button class="btn sm" disabled={d.video_t == null} title={d.video_t == null ? 'This decision has no video time.' : 'Pin the nearest rendered frame'} onclick={() => show(d.video_t)}>Show me</button><button class="btn sm" onclick={() => (dismissed = [...dismissed, d.id])}>Keep</button></div>
            </li>
          {/each}
        </ol>
      </section>
    {/if}

    {#if !waitingNow && next.length}
      <section>
        <h3 class="label">Up next</h3>
        <ol class="queue">
          {#each next as n, i (i)}<li><span>{n.text}</span></li>{/each}
        </ol>
      </section>
    {/if}

    {#if a.considering}
      {@const c = a.considering}
      <section class="deciding enter" aria-label="Deciding between">
        <h3 class="label">Deciding between</h3>
        <p class="q">{c.question}</p>
        {#if c.criteria.length}<p class="crit">by {c.criteria.join(', ')}</p>{/if}
        <div class="cands">
          {#each c.candidates as cand (cand.id)}
            <div class="cand">
              {#if preview(cand.preview)}<img src={preview(cand.preview)} alt="" />{/if}
              <div class="what">
                <b>{cand.label}</b>
                {#if cand.score != null}<span class="score num" role="meter" aria-label="Score of {cand.label}" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(cand.score * 100)}><span class="meter"><i style="width:{Math.round(cand.score * 100)}%"></i></span>{Math.round(cand.score * 100)}</span>{/if}
                {#if cand.evidence}<small>{cand.evidence}</small>{/if}
              </div>
              <button class="btn" aria-label="Pick this: {cand.label}" onclick={() => pick(c.id, cand)}>Pick this</button>
            </div>
          {/each}
        </div>
      </section>
    {/if}

    {#if a.uncertain.length && quietQuestions && !questionsOpen}
      <button class="qrow" onclick={() => (questionsOpen = true)}><span>Questions for you</span><b class="badge num">{a.uncertain.length}</b><Icon name="chevron-down" size={14} /></button>
    {:else if a.uncertain.length}
      <section>
        <h3 class="label">Questions for you</h3>
        {#each a.uncertain as u (u.id)}
          <div class="ask enter">
            <p><Icon name="question" size={14} /> {u.question}</p>
            {#if u.default}<small>{u.assumption ? 'Assuming' : 'If you do not answer'}: {u.default}</small>{/if}
            <div class="opts">
              {#each u.options as o (o)}<button class="btn sm" onclick={() => answer(u.id, o)}>{o}</button>{/each}
              <button class="btn sm ghost" onclick={() => answer(u.id, null)}>Let the agent decide</button>
            </div>
          </div>
        {/each}
      </section>
    {/if}

    <section aria-label="Agent decisions">
      <div class="dh">
        <h3 class="label">Decisions{skipped ? ` · ${skipped} skipped` : ''}</h3>
      </div>
      {#if shownGroups.length}
        <div class="groups">
          {#each shownGroups as group (group.id)}
            {#if group.count === 1}
              {@const d = group.items[0]}
              {@const confidence = confidenceWord(d.confidence)}
              <div class="decision-group single" class:accepted={accepted.includes(group.id)}>
                <button class="decision-title" disabled={d.video_t == null} title={d.video_t == null ? 'This decision has no video time.' : 'Pin the nearest rendered frame'} onclick={() => show(d.video_t)}>{d.choice}</button>
                {@render conf(confidence)}{#if worthIds.has(d.id) && worthALookSection}<span class="wl">Also in Worth a look</span>{/if}
                <p class="single-why">{d.why}</p>
                {#if d.rejected.length}<p class="rej">Instead of: {d.rejected.map((x) => x.label + (x.why ? ` (${x.why})` : '')).join('; ')}</p>{/if}
                <small class="where-from">{group.name}{ago(d.t) ? ` · ${ago(d.t)}` : ''}</small>
                {#if d.raw}<details class="raw"><summary>Details</summary><p class="mono">{d.raw}</p></details>{/if}
                <div class="group-actions"><button class="btn sm" onclick={() => (accepted = [...new Set([...accepted, group.id])])}>{accepted.includes(group.id) ? 'Kept' : 'Keep'}</button><button class="btn sm" onclick={() => rejectGroup(group.id, group.name)}>Reject</button></div>
              </div>
            {:else}
            <div class="decision-group" class:accepted={accepted.includes(group.id)}>
              <button class="group-row" aria-expanded={openGroups.includes(group.id)} onclick={() => toggleGroup(group.id)}>
                <span class="group-icon" aria-hidden="true"><Icon name={group.id === 'sound' ? 'note' : group.id === 'titles' ? 'note' : group.id === 'broll' ? 'film' : group.id === 'camera' ? 'eye' : group.id === 'layout' ? 'split' : 'spark'} /></span>
                <span class="group-copy"><b>{group.name}</b><small>{groupSummary(group)}</small></span>
                <span class="count num">{group.count}</span>
                {#if group.unsure}<span class="unsure num"><Icon name="warn" size={13} />{group.unsure} unsure</span>{/if}
                <Icon name="chevron-down" size={14} />
              </button>
              {#if openGroups.includes(group.id)}
                <div class="group-actions"><button class="btn sm" onclick={() => (accepted = [...new Set([...accepted, group.id])])}>{accepted.includes(group.id) ? 'Kept' : 'Keep all'}</button><button class="btn sm" onclick={() => (confirmReject = { id: group.id, name: group.name, count: group.count })}>Reject all</button></div>
                <ol class="decs">
                  {#each group.items as d (d.id)}
                    {@const confidence = confidenceWord(d.confidence)}
                    <li class="enter">
                      <button class="decision-title" disabled={d.video_t == null} title={d.video_t == null ? 'This decision has no video time.' : 'Pin the nearest rendered frame'} onclick={() => show(d.video_t)}>{d.choice}</button>
                      {@render conf(confidence)}{#if worthIds.has(d.id) && worthALookSection}<span class="wl">Also in Worth a look</span>{/if}
                      <p>{d.why}</p>
                      {#if d.rejected.length}<p class="rej">Instead of: {d.rejected.map((x) => x.label + (x.why ? ` (${x.why})` : '')).join('; ')}</p>{/if}
                      <small>{d.stage ? plainStage(d.stage).replace(/^the /, '') : ''}{ago(d.t) ? ` · ${ago(d.t)}` : ''}</small>
                      {#if d.raw}<details class="raw"><summary>Details</summary><p class="mono">{d.raw}</p></details>{/if}
                    </li>
                  {/each}
                </ol>
              {/if}
            </div>
            {/if}
          {/each}
        </div>
      {:else}
        <p class="quiet">{a.seen ? 'No decisions yet.' : 'The agent reports each choice here, with its reasons and the options it turned down.'}</p>
      {/if}
    </section>

    {#if app.caps.thread}<ThreadPanel take={s.take} profile={s.profile} onrun={() => void s.refresh()} />{/if}
  </div>
</aside>
{#if confirmReject}
  <ConfirmDialog title="Reject {confirmReject.count} {confirmReject.name.toLowerCase()} decisions?" message="This asks the agent to redo all {confirmReject.count} in the next run. You can undo it in Review before saving." confirmLabel="Reject all" cancelLabel="Keep them" destructive onconfirm={() => { const g = confirmReject!; confirmReject = null; rejectGroup(g.id, g.name); }} oncancel={() => (confirmReject = null)} />
{/if}

<style>
  .agent { display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  header { display: flex; align-items: center; gap: 10px; padding: 14px 16px; border-bottom: 1px solid var(--c-line); }
  header h2 { font-size: var(--fs-lg); }
  header p { color: var(--c-muted); font-size: var(--fs-sm); }
  .av { width: 34px; height: 34px; border-radius: var(--r-md); display: grid; place-items: center; color: var(--c-muted); background: var(--c-raised); }
  .scroll { overflow: auto; padding: 8px 16px 16px; display: flex; flex-direction: column; gap: 16px; }
  section h3 { margin: 8px 0 8px; }
  .now { display: flex; gap: 10px; align-items: flex-start; padding: 10px 12px; border-radius: var(--r-sm); background: var(--c-raised); border: 1px solid var(--c-line); }
  .now b { display: block; font-weight: 600; }
  .now.wait { color: var(--c-muted); border-color: var(--c-muted); }
  .now.wait b { color: var(--c-text); }
  .st { font-size: var(--fs-sm); color: var(--c-muted); }
  .pulse { width: 8px; height: 8px; margin-top: 6px; border-radius: 50%; background: var(--c-text); box-shadow: 0 0 0 4px var(--c-hover); animation: pulse 1.6s ease-in-out infinite; flex: none; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); }
  .queue { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
  .queue li { display: flex; flex-direction: column; padding: 8px 10px; border-left: 2px solid var(--c-line); }
  /* the choice the agent is weighing: one row per candidate, its score as a bar, and a plain button to overrule */
  .deciding { padding: var(--s-5); border-radius: var(--r-md); border: 1px solid var(--c-line); }
  .deciding h3 { margin-top: 0; }
  .q { font-weight: 600; }
  .crit { color: var(--c-muted); font-size: var(--fs-sm); margin-bottom: var(--s-4); }
  .cands { display: grid; }
  .cand { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s-2) var(--s-5); padding: var(--s-4) 0; border-top: 1px solid var(--c-line); }
  .cand:last-child { padding-bottom: 0; }
  .cand img { grid-column: 1 / -1; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: var(--r-sm); }
  .cand .what { display: grid; gap: var(--s-1); min-width: 0; }
  .cand small { color: var(--c-muted); font-size: var(--fs-sm); }
  .score { display: flex; align-items: center; gap: var(--s-4); font-size: var(--fs-sm); color: var(--c-muted); }
  .meter { flex: 1; height: 4px; background: var(--c-line); }
  .meter i { display: block; height: 100%; background: var(--c-text); }
  .ask { padding: 10px; border-radius: var(--r-sm); background: var(--c-raised); border: 1px solid var(--c-line); margin-bottom: 8px; }
  .ask p { display: flex; gap: 6px; align-items: flex-start; font-weight: 500; }
  .ask small { color: var(--c-muted); display: block; margin: 4px 0 8px; }
  .opts { display: flex; flex-wrap: wrap; gap: 6px; }
  @media (pointer: coarse) {
    .opts { gap: 8px; }
  }
  .dh { display: flex; align-items: center; justify-content: space-between; }
  .worth, .decs { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s-4); }
  .worth li { padding: var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-raised); }
  .worth b { display: block; }
  .worth p { margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  .item-actions, .group-actions { display: flex; gap: var(--s-4); margin-top: var(--s-4); }
  .confidence { display: inline-flex; align-items: center; gap: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  .wl { margin-left: var(--s-4); color: var(--c-faint); font-size: var(--fs-sm); }
  .conf-icon { display: inline-grid; place-items: center; width: 14px; height: 14px; color: var(--c-warning); }
  .conf-icon i { width: 8px; height: 8px; box-sizing: border-box; border-radius: 50%; background: var(--c-muted); }
  .conf-icon i.hollow { background: transparent; border: 1.5px solid var(--c-muted); }
  .decision-group.single { display: flex; flex-direction: column; gap: var(--s-2); }
  .decision-group.single .rej { color: var(--c-faint); font-size: var(--fs-sm); margin: 0; }
  .single-why, .where-from { color: var(--c-muted); font-size: var(--fs-sm); margin: 0; }
  .where-from { color: var(--c-faint); font-size: var(--fs-sm); }
  .groups { display: flex; flex-direction: column; gap: var(--s-4); }
  .decision-group { padding: var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-raised); }
  .decision-group.accepted { border-color: var(--c-success); }
  .group-row { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto auto; align-items: center; gap: var(--s-4); width: 100%; min-height: 44px; padding: 0; border: 0; background: transparent; color: var(--c-text); text-align: left; }
  .group-copy { display: flex; flex-direction: column; min-width: 0; }
  .group-copy small { overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); text-overflow: ellipsis; white-space: nowrap; }
  .group-icon { display: grid; place-items: center; color: var(--c-muted); }
  .count { color: var(--c-muted); }
  .unsure { display: flex; align-items: center; gap: var(--s-2); color: var(--c-warning); font-size: var(--fs-sm); }
  .group-actions { justify-content: flex-end; margin-top: 0; }
  .decs { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
  .decs { margin-top: var(--s-4); }
  .decs li { padding: var(--s-4); border-top: 1px solid var(--c-line); }
  .decision-title { min-height: 36px; padding: 0; border: 0; background: transparent; color: var(--c-text); font: inherit; font-weight: 600; text-align: left; }
  .decision-title:disabled { cursor: default; }
  .decs p { color: var(--c-muted); font-size: var(--fs-sm); margin-top: 2px; }
  .decs .rej { color: var(--c-faint); }
  .decs small { color: var(--c-faint); font-size: var(--fs-sm); }
  .qrow { display: flex; align-items: center; gap: var(--s-4); width: 100%; min-height: 44px; padding: 0 var(--s-5); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-text); font: inherit; text-align: left; }
  .qrow span { flex: 1; }
  .badge { min-width: 22px; padding: 0 6px; border-radius: var(--r-xs); background: var(--c-raised); color: var(--c-muted); text-align: center; font-size: var(--fs-sm); }
  .raw summary { color: var(--c-faint); font-size: var(--fs-sm); margin-top: 4px; }
  .raw p { color: var(--c-faint); font-size: var(--fs-sm); word-break: break-all; }
  @media (pointer: coarse) { .item-actions .btn, .group-actions .btn, .decision-title { min-height: 44px; } }
</style>
