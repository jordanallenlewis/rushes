<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { tick } from 'svelte';
  import type { RunSummary, RemedyAction } from '../lib/runState';
  import { costLine, failureMeta } from '../lib/runState';
  import { overallProgress, leadStage, type RunView } from '../lib/runModel';
  import Icon from './Icon.svelte';

  let {
    oncontrol, summary, run, lastSecs, detailsOpen = false, allSigned = false, busy = false,
    ontoggle, onremedy, onsign, onboard, onreview, onoutputs, onresume, master = false, changed = false, onretry, oncheck, readOnly = false,
  }: {
    oncontrol?: () => void; summary: RunSummary; run: RunView; lastSecs: Record<string, number>; detailsOpen?: boolean; allSigned?: boolean; busy?: boolean;
    ontoggle: () => void; onremedy: (action: RemedyAction) => void; onsign: () => void; onboard?: () => void; onreview: () => void;
    onoutputs: () => void; onresume: () => void;
    master?: boolean; changed?: boolean; onretry?: () => void; oncheck?: () => void;
    /** #352: the run's profile is not installed here: nothing here re-runs or signs it */
    readOnly?: boolean;
  } = $props();
  const finalCheck = $derived(!!summary.failure?.checks);
  const watch = $derived(finalCheck && master);
  const repair = $derived(summary.failure?.repair);
  const early = $derived(summary.starting || summary.kind === 'starting');
  const cur = $derived(early ? null : leadStage(run, lastSecs));
  const progress = $derived(early ? null : overallProgress(run, lastSecs));
  const finishing = $derived(summary.finishing && (summary.needsYou?.next === 'retry' || !!summary.failure?.storyboardMissing));
  const going = $derived(['running', 'paused', 'starting'].includes(summary.kind) || finishing);
  const eta = $derived.by(() => {
    const text = summary.eta.text;
    if (!text) return summary.kind === 'starting' ? { text: 'estimating…', known: false } : null;
    if (/^estimating/i.test(text)) return { text: 'estimating…', known: false };
    return { text: `${text.charAt(0).toLowerCase()}${text.slice(1)}${/left$/.test(text) ? '' : ' left'}`, known: true };
  });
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

{#snippet recovery()}
  <button class="btn primary" disabled={busy} onclick={onretry}>Try again</button>
  <button class="btn" disabled={busy} onclick={onboard}>Edit storyboard</button>
{/snippet}
<section class="status-strip {summary.kind}">
  <div class="top">
    <h1 role={summary.failure ? 'alert' : undefined} aria-live="polite">{summary.headline}</h1>
    {#if going}
      {#if cur}<span class="step num">Step {cur.index + 1} of {run.order.length}</span>{/if}
      {#if eta?.known}<span class="eta num">{eta.text}</span>{/if}
      {#if oncontrol}<button class="btn going" class:primary={summary.kind === 'paused'} disabled={busy} onclick={oncontrol}><Icon name={summary.kind === 'paused' ? 'play' : app.caps.pause === false ? 'stop' : 'pause'} />{summary.kind === 'paused' ? 'Resume' : app.caps.pause === false ? 'Cancel' : 'Pause'}</button>{/if}
    {:else if summary.needsCheck && master && !readOnly && oncheck}
      <button class="btn primary" disabled={busy} onclick={oncheck}>Run final check</button>
    {:else if summary.kind === 'done'}
      {@const publish = allSigned && master && summary.checksPassed}
      <button class="btn primary" onclick={publish ? onoutputs : onreview}>{publish ? 'Publish' : 'Review'}</button>
    {:else if summary.kind === 'stopped' && !readOnly}
      <button class="btn primary" disabled={busy} onclick={onresume}>Resume</button>
    {:else if summary.kind === 'needs-you' && summary.needsYou && !readOnly}
      {#if summary.needsYou.group === 'cut'}<button class="btn watch" onclick={onreview}><Icon name="play" />Watch the cut</button>{/if}
      {#if summary.needsYou.next === 'sign'}<button class="btn primary" disabled={busy} onclick={onsign}>Sign off the {summary.needsYou.group}</button>
      {:else if summary.needsYou.next === 'retry'}{@render recovery()}
      {:else if summary.needsYou.next === 'build'}<button class="btn primary" disabled={busy} onclick={onresume}>{summary.needsYou.resumes ? 'Continue' : 'Build'}</button>
      {:else}<button class="btn primary" onclick={onboard}>Open the storyboard</button>{/if}
    {:else if summary.failure}
      <button class="btn ghost" aria-expanded={detailsOpen} onclick={ontoggle}>Details</button>
      {#if summary.failure.storyboardMissing && !readOnly}{@render recovery()}
      {:else if detailsOpen && (summary.failure.remedy || finalCheck)}<!-- repair actions below -->
      {:else if summary.failure.remedy && !readOnly}
        <button class="btn primary" disabled={busy || summary.finishing} onclick={() => onremedy(summary.failure!.remedy!.primary)}>{summary.failure.remedy.primary.label}</button>
      {:else if finalCheck}
        <button class="btn primary" onclick={onreview}>Review the edit</button>
      {:else if !readOnly}
        <button class="btn primary" disabled={busy || summary.finishing} onclick={onretry}>Try again</button>
      {/if}
    {/if}
  </div>
  {#if going}
    <div class="meter" role="progressbar" aria-label="Edit progress" aria-valuenow={progress == null ? undefined : Math.round(progress * 100)}><i style:width={(progress ?? 0) * 100 + '%'}></i></div>
  {/if}
  {#if finishing}<p class="why">The remaining steps are finishing. You can continue after that.</p>{/if}
  {#if summary.failure && !detailsOpen}<p class="why">{summary.failure.why}</p>{/if}
  {#if summary.kind === 'needs-you' && summary.needsYou}<p class="why">{summary.needsYou.group ? `This covers ${summary.needsYou.covers}.` : summary.needsYou.covers}</p>{/if}
  {#if detailsOpen && summary.kind === 'failed' && summary.failure}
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
            <summary class="btn" class:primary={!watch}>See the repair step</summary>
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
  {/if}
</section>

<style>
  .status-strip { position: relative; min-width: 0; }
  .top { display: flex; align-items: center; gap: var(--s-5); min-height: var(--h-md); }
  h1 { flex: 1; font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); font-variation-settings: 'opsz' 32; }
  .step, .eta, .why { color: var(--c-muted); font-size: var(--fs-sm); }
  .meter { height: 3px; background: var(--c-line); margin-top: var(--s-4); }
  .meter i { display: block; height: 100%; background: var(--c-text); }
  @container (max-width: 600px) {
    .step { display: none; }
    .top { gap: var(--s-3); }
    h1 { font-size: var(--fs-xl); line-height: var(--lh-xl); min-width: 0; }
    /* what goes on has a line of its own, so a longer sentence never moves the picture under it */
    .failed .top, .needs-you .top, .top:has(.eta, .going) { flex-wrap: wrap; }
    .failed h1, .needs-you h1, .top:has(.eta, .going) h1 { flex-basis: 100%; }
    .top .eta { flex: 1; text-align: left; }
    .top .going { margin-left: auto; }
  }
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
  .failed .why, .failed h1, .needs-you h1 { overflow-wrap: anywhere; }
  .failed .actions .btn { max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
  .repair { min-width: 0; max-width: 100%; }
  .technical pre { white-space: pre-wrap; user-select: text; margin-top: var(--s-4); padding: var(--s-4); border-radius: var(--r-sm); background: var(--c-raised); overflow-wrap: anywhere; }
  .groups { list-style: none; display: grid; gap: var(--s-4); margin: 0; padding: 0; }
  .groups li { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); min-width: 0; }
  .g-text { flex: 1 1 240px; min-width: 0; }
  .groups .why { margin-top: var(--s-1); }
  .label { font-weight: 600; }
  .count, .more { color: var(--c-faint); font-size: var(--fs-sm); }
</style>
