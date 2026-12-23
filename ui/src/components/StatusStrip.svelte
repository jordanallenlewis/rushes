<script lang="ts">
  // The head of the run screen, with no card around it: what is happening now in one large line, a quiet line of
  // where it is and how long it has left, then whatever the state needs (the fix for a failure, the sign-off, the
  // way on to the review) and the phase rail.
  import { onMount, tick } from 'svelte';
  import type { ComputerNames, RunSummary, RemedyAction } from '../lib/runState';
  import { computeLine, costLine, failureMeta, phases as phaseViews } from '../lib/runState';
  import { fmtTime, leadStage, type RunView } from '../lib/runModel';
  import Icon from './Icon.svelte';
  import PhaseBar from './PhaseBar.svelte';
  import WhereStepsRun from './WhereStepsRun.svelte';
  import { app } from '../lib/app.svelte';

  let {
    names, summary, run, lastSecs, detailsOpen = false, allSigned = false, busy = false,
    ontoggle, onremedy, onsign, onreview, onoutputs, onresume, master = false, changed = false, onretry, readOnly = false,
  }: {
    names?: ComputerNames; summary: RunSummary; run: RunView; lastSecs: Record<string, number>; detailsOpen?: boolean; allSigned?: boolean; busy?: boolean;
    ontoggle: () => void; onremedy: (action: RemedyAction) => void; onsign: () => void; onreview: () => void;
    onoutputs: () => void; onresume: () => void;
    master?: boolean; changed?: boolean; onretry?: () => void;
    /** #352: the run's profile is not installed here: nothing here re-runs or signs it */
    readOnly?: boolean;
  } = $props();
  const finalCheck = $derived(!!summary.failure?.checks);
  const watch = $derived(finalCheck && master);
  const repair = $derived(summary.failure?.repair);
  const ps = $derived(phaseViews(run, lastSecs));
  const cur = $derived(leadStage(run, lastSecs));
  const compute = $derived(computeLine(run, lastSecs, names));
  const started = $derived(run.started == null ? null : new Date(run.started * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }));
  const going = $derived(summary.kind === 'running' || summary.kind === 'starting' || summary.kind === 'paused');
  // A run that is going needs no icon: the headline says what it does. The others say their state with one.
  const icon = $derived(summary.kind === 'failed' ? 'octagon' : summary.kind === 'needs-you' ? 'person' : summary.kind === 'done' ? 'check' : summary.kind === 'running' || summary.kind === 'starting' ? null : 'pause');
  // The clock for "elapsed": a tick a second, only while this is on screen.
  let now = $state(Date.now() / 1000);
  onMount(() => {
    const timer = setInterval(() => (now = Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  });
  const elapsed = $derived(going && run.started != null ? fmtTime(Math.max(0, now - run.started)) : '');
  const eta = $derived.by(() => {
    const text = summary.eta.text;
    if (!text) return summary.kind === 'starting' ? { text: 'estimating…', known: false } : null;
    if (/^estimating/i.test(text)) return { text: 'estimating…', known: false };
    return { text: `${text.charAt(0).toLowerCase()}${text.slice(1)}${/left$/.test(text) ? '' : ' left'}`, known: true };
  });
  const phaseName = $derived(cur ? (ps.find((p) => p.segments.some((x) => x.stage === cur.name))?.name ?? 'Run') : null);
  let whereOpen = $state(false);
  let whereButton = $state<HTMLButtonElement>();
  let reportText = $state<HTMLPreElement>();
  let copyStatus = $state('');
  const report = $derived.by(() => {
    const failure = summary.failure;
    if (!failure) return '';
    const t = failure.technical;
    const settings = failure.remedy ? [...failure.remedy.primary.set, ...(failure.remedy.fallback?.set ?? [])] : [];
    return [
      t.stage && `Stage: ${t.stage}`,
      t.kind && `Kind: ${t.kind}`,
      t.message,
      t.fix && `Fix: ${t.fix}`,
      t.gates.length && `Gates: ${t.gates.join(', ')}`,
      settings.length && `Config: ${settings.join(', ')}`,
      failureMeta(failure),
    ].filter(Boolean).join('\n');
  });

  // Diagnostics, fixes and configuration can contain transcript text or local paths.
  const publicReport = $derived.by(() => {
    const t = summary.failure?.technical;
    const identifier = /^[a-z][a-z0-9_:-]*$/i;
    return [
      t?.stage && identifier.test(t.stage) && `Stage: ${t.stage}`,
      t?.kind && identifier.test(t.kind) && `Kind: ${t.kind}`,
    ].filter(Boolean).join('\n') || 'Rushes run failed';
  });
  let selectReport = $state(false);

  async function copyReport() {
    try {
      await navigator.clipboard.writeText(publicReport);
      selectReport = false;
      copyStatus = 'Report copied';
    } catch {
      selectReport = true;
      await tick();
      if (reportText) {
        getSelection()?.selectAllChildren(reportText);
        copyStatus = 'Report selected. Use Copy on your device.';
      }
    }
  }
</script>

<section class="status-strip {summary.kind}">
  <div class="top">
    <div class="headline-wrap">
      {#if icon}<span class="state-icon" aria-hidden="true"><Icon name={icon} size={20} /></span>{/if}
      <div class="heads">
        <h1 role={summary.kind === 'failed' ? 'alert' : undefined}>{summary.headline}</h1>
        {#if going || (summary.kind === 'done' && started)}
          <p class="sub" title={started ? `Started ${started}${summary.eta.finish ? `, ${summary.eta.finish}` : ''}` : undefined}>
            {#if going && cur && phaseName}<span>{phaseName}</span><span class="num">step {cur.index + 1} of {run.order.length}</span>{/if}
            {#if elapsed}<span class="num elapsed">{elapsed} elapsed</span>{/if}
            {#if going && eta}<span class="num eta" class:unknown={!eta.known}>{eta.text}</span>{/if}
            {#if summary.kind === 'done'}<span class="num">Started {started}</span>{/if}
          </p>
        {/if}
      </div>
    </div>
    <button class="details btn ghost" aria-expanded={detailsOpen} onclick={ontoggle} title="Details (G)">Details <Icon name="chevron-down" size={14} /></button>
  </div>

  {#if summary.kind === 'failed' && summary.failure}
    <div class="block">
    {#if summary.failure.groups?.length}
      <!-- #684: one entry per fix, the most failures first; the card's own buttons below carry the leading fix -->
      <ul class="groups" aria-label="Failed checks by fix">
        {#each summary.failure.groups as group (group.key)}
          <li>
            <div class="g-text">
              <p><span class="label">{group.label}</span> <span class="count">{group.checks.length} {group.checks.length === 1 ? 'check' : 'checks'}</span></p>
              <p class="why">{group.checks[0].sentence}{#if group.checks.length > 1}{' '}<span class="more">and {group.checks.length - 1} more</span>{/if}</p>
            </div>
            {#if group.remedy && group.remedy !== summary.failure.remedy && !readOnly}
              <button class="btn sm" disabled={busy || summary.finishing} onclick={() => onremedy(group.remedy!.primary)}><Icon name="rerun" size={14} />{group.remedy.primary.label}</button>
            {:else if !group.remedy}
              <button class="btn sm ghost" onclick={onreview}>Review</button>
            {/if}
          </li>
        {/each}
      </ul>
    {:else}
      <p class="why">{summary.failure.why}</p>
    {/if}
    {#if finalCheck || summary.failure.remedy}
      <div class="actions">
        {#if watch}<button class="btn primary" onclick={onoutputs}><Icon name="play" />Watch the video</button>{/if}
        {#if summary.failure.remedy && !readOnly}
          <button class="btn" class:primary={!watch} disabled={busy || summary.finishing} onclick={() => onremedy(summary.failure!.remedy!.primary)}><Icon name="rerun" />{summary.failure.remedy.primary.label}</button>
          {#if summary.failure.remedy.fallback}<button class="btn" disabled={busy || summary.finishing} onclick={() => onremedy(summary.failure!.remedy!.fallback!)}>{summary.failure.remedy.fallback.label}</button>{/if}
        {:else if repair}
          <details class="repair">
            <summary class="btn" class:primary={!watch}>{repair.profile_key ? `Check ${repair.profile_key}` : 'See the repair step'}</summary>
            <p class="why">{repair.fix ?? repair.command}</p>
          </details>
        {:else if finalCheck}
          <button class="btn" class:primary={!watch} onclick={onreview}>Review the edit</button>
        {/if}
        {#if finalCheck && changed && onretry && !readOnly}
          <button class="btn" disabled={busy || summary.finishing} onclick={onretry}>Try again</button>
        {/if}
      </div>
      {#if summary.failure.remedy && !readOnly}
        {#if summary.finishing}<p class="finishing">The remaining steps are finishing.</p>{/if}
        <p class="cost">Rushes reuses finished work that hasn’t changed. {costLine(summary.failure.remedy.primary)}</p>
      {/if}
    {/if}
    {#if summary.failure.technical.reportable}
      <p class="why">If it stops here again, the fault is in Rushes. Copy the report and open an issue.</p>
      <button class="btn sm" onclick={copyReport}><Icon name="copy" size={14} />Copy report</button>
    {/if}
    <p class="meta">Your recording is untouched. Finished steps are kept.</p>
    {#if selectReport}<pre class="mono" bind:this={reportText}>{publicReport}</pre>{/if}
    <details class="technical">
      <summary>Technical details</summary>
      <pre class="mono">{report}</pre>
      {#if !summary.failure.technical.reportable}
        <button class="btn sm" onclick={copyReport}><Icon name="copy" size={14} />Copy report</button>
      {/if}
    </details>
    <span role="status">{copyStatus}</span>
    </div>
  {:else if summary.kind === 'needs-you' && summary.needsYou && !readOnly}
    {#if summary.needsYou.covers}<p class="why">{summary.needsYou.waits} This covers {summary.needsYou.covers}.</p>{:else}<p class="why">{summary.needsYou.waits}</p>{/if}
    {#if summary.needsYou.group}
      <div class="needs-grid">
        <div class="actions"><button class="btn primary" disabled={busy} onclick={onsign}><Icon name="check" />Sign off the {summary.needsYou.group}</button><button class="btn" onclick={onreview}>Ask for changes</button><button class="btn ghost" onclick={onreview}><Icon name="eye" />Compare before / after</button></div>
        <ol class="sign-steps" aria-label="Sign-off steps">
          {#each summary.needsYou.steps as step (step.group)}
            <li class={step.state}>{step.label} {step.state === 'signed' ? '✓ signed' : step.state === 'current' ? '(now)' : step.state === 'next' ? '(next)' : 'changed since you signed'}</li>
          {/each}
        </ol>
      </div>
    {:else}
      <div class="actions"><button class="btn primary" onclick={onsign}><Icon name="person" />Open the agent panel</button></div>
    {/if}
  {:else if summary.kind === 'done'}
    <div class="actions"><button class="btn primary" onclick={allSigned ? onoutputs : onreview}>{allSigned ? 'Publish' : 'Review'}</button><button class="btn" onclick={onoutputs}><Icon name="play" />Open video</button></div>
  {:else if summary.kind === 'stopped' && !readOnly}
    <div class="actions"><button class="btn primary" disabled={busy} onclick={onresume}><Icon name="play" />Resume from {summary.stoppedStage ?? run.failed ?? run.current ?? 'the stopped stage'}</button></div>
  {/if}

  <!-- a finished run folds the rail into its one headline; Details still lists every step -->
  {#if ps.length && summary.kind !== 'done'}<PhaseBar phases={ps} waitingForSignoff={summary.kind === 'needs-you'} />{/if}
  {#if compute}<p class="compute"><Icon name="chip" />{compute} <button bind:this={whereButton} class="where" aria-label="Where steps run" onclick={() => (whereOpen = true)}>Devices</button></p>{/if}
</section>
{#if whereOpen}<WhereStepsRun {names} {run} {lastSecs} live={app.caps.stage_devices === true} returnTo={whereButton} onclose={() => (whereOpen = false)} />{/if}

<style>
  .status-strip { position: relative; min-width: 0; }
  .top { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: start; gap: var(--s-6); }
  .headline-wrap { display: flex; min-width: 0; gap: var(--s-4); }
  .heads { min-width: 0; }
  .state-icon { flex: none; display: grid; place-items: center; width: 24px; height: var(--lh-3xl); color: var(--c-muted); }
  .failed .state-icon { color: var(--c-danger); }
  .done .state-icon { color: var(--c-success); }
  h1 { font-size: var(--fs-3xl); line-height: var(--lh-3xl); font-weight: var(--fw-3xl); letter-spacing: -0.01em; }
  .sub, .why { color: var(--c-muted); font-size: var(--fs-md); line-height: var(--lh-md); }
  .sub { display: flex; flex-wrap: wrap; margin-top: var(--s-2); }
  .sub span { white-space: nowrap; }
  .sub span + span::before { content: '·'; margin: 0 var(--s-3); color: var(--c-faint); }
  .sub .unknown { color: var(--c-faint); }
  .meta, .cost, .finishing { color: var(--c-faint); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .why, .meta { margin-top: var(--s-4); }
  /* a failure is one block: what stopped, why in a line, and the fix as the one primary */
  .block { margin-top: var(--s-6); padding: var(--s-5) var(--s-6); border-left: 2px solid var(--c-danger); border-radius: var(--r-xs); background: var(--c-raised); }
  .block > :first-child { margin-top: 0; }
  .actions { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); margin-top: var(--s-6); }
  .cost, .finishing { margin-top: var(--s-4); }
  .finishing { color: var(--c-danger); }
  .technical { margin-top: var(--s-6); color: var(--c-muted); font-size: var(--fs-sm); }
  .failed .btn.sm { margin-top: var(--s-4); }
  .failed .why { overflow-wrap: anywhere; }
  .failed .actions .btn { max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
  .repair { min-width: 0; max-width: 100%; }
  .technical pre { white-space: pre-wrap; user-select: text; margin-top: var(--s-4); padding: var(--s-4); border-radius: var(--r-sm); background: var(--c-raised); overflow-wrap: anywhere; }
  .groups { list-style: none; display: grid; gap: var(--s-4); margin: 0; padding: 0; }
  .groups li { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); min-width: 0; }
  .g-text { flex: 1 1 240px; min-width: 0; }
  .groups .why { margin-top: var(--s-1); }
  .label { font-weight: 600; }
  .count, .more { color: var(--c-faint); font-size: var(--fs-sm); }
  .needs-grid { display: grid; grid-template-columns: 1fr auto; gap: var(--s-6); align-items: center; }
  .sign-steps { display: flex; gap: var(--s-4); list-style: none; margin: var(--s-6) 0 0; padding: 0; color: var(--c-muted); font-size: var(--fs-sm); }
  .sign-steps .signed { color: var(--c-success); }
  .sign-steps .current { color: var(--c-muted); }
  .sign-steps .stale { color: var(--c-warning); }
  .compute { overflow-wrap: anywhere; display: flex; align-items: center; gap: var(--s-4); margin-top: var(--s-5); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .where { min-height: 28px; padding: 0 var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-xs); background: var(--c-raised); color: var(--c-muted); font: inherit; font-size: var(--fs-sm); }
  @media (pointer: coarse) { .where { min-height: 44px; } }
  @media (max-width: 600px) {
    h1 { font-size: var(--fs-xl); line-height: var(--lh-xl); }
    .state-icon { height: var(--lh-xl); }
    .block { padding: var(--s-5); }
    .details { font-size: 0; min-width: 44px; }
    .needs-grid { display: block; }
    .sign-steps { flex-wrap: wrap; }
  }
</style>
