<script lang="ts">
  import { tick } from 'svelte';
  import type { RunSummary, RemedyAction } from '../lib/runState';
  import { costLine, failureMeta } from '../lib/runState';
  import { ISSUES_URL } from '../lib/home';
  import { publicTrace, shortPaths } from '../lib/traceback';
  import Icon from './Icon.svelte';

  // The heading of the Run page and, when something failed, what is known about it. What to do about a run is in the line
  // under the toolbar (RunLine), the same on every page.
  let {
    summary, detailsOpen = false, allSigned = false, busy = false, ontoggle, onremedy, onreview, onoutputs, master = false, changed = false, onretry, readOnly = false,
  }: {
    summary: RunSummary; detailsOpen?: boolean; allSigned?: boolean; busy?: boolean;
    ontoggle: () => void; onremedy: (action: RemedyAction) => void; onreview: () => void; onoutputs: () => void;
    master?: boolean; changed?: boolean; onretry?: () => void;
    /** #352: the run's profile is not installed here: nothing here re-runs or signs it */
    readOnly?: boolean;
  } = $props();
  const said = $derived(['starting', 'running', 'paused', 'needs-you', 'stopped', 'loading'].includes(summary.kind));
  const finalCheck = $derived(!!summary.failure?.checks);
  const watch = $derived(finalCheck && master);
  const repair = $derived(summary.failure?.repair);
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
    ].filter(Boolean).map((line) => shortPaths(String(line))).join('\n');
  });

  const publicReport = $derived.by(() => {
    const t = summary.failure?.technical;
    const identifier = /^[a-z][a-z0-9_:-]*$/i;
    return [
      t?.stage && identifier.test(t.stage) && `Stage: ${t.stage}`,
      t?.kind && identifier.test(t.kind) && `Kind: ${t.kind}`,
      t?.kind === 'internal' && publicTrace(t.message),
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

<!-- what goes on, waits or stopped is in the line right above: here it is only the page's heading for a screen reader -->
<section class="status-strip {summary.kind}" class:sr-only={said}>
  <div class="top">
    <h1 role={summary.failure ? 'alert' : undefined} aria-live="polite">{summary.headline}</h1>
    {#if summary.kind === 'done'}<button class="btn primary" onclick={allSigned ? onoutputs : onreview}>{allSigned ? 'Publish' : 'Review'}</button>{/if}
    {#if summary.failure}<button class="btn ghost" aria-expanded={detailsOpen} onclick={ontoggle}>Details</button>{/if}
  </div>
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
    {#if summary.failure.technical.reportable && summary.failure.technical.kind !== 'internal'}
      <p class="why">If it stops here again, the fault is in Rushes. Copy the report and open an issue.</p>
    {/if}
    {#if summary.failure.technical.reportable}
      <button class="btn sm" onclick={copyReport}><Icon name="copy" size={14} />Copy report</button>
      <a class="btn sm ghost" href={ISSUES_URL} target="_blank" rel="noopener noreferrer">Open an issue</a>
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
  h1 { flex: 1; font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: 600; }
  .why { color: var(--c-muted); font-size: var(--fs-sm); }
  @container (max-width: 600px) {
    .top { gap: var(--s-3); }
    h1 { font-size: var(--fs-lg); min-width: 0; }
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
  .failed .why { overflow-wrap: anywhere; }
  .top .btn { max-width: 100%; }
  .failed :is(.top, .actions) .btn { max-width: 100%; height: auto; min-height: var(--h-sm); padding-block: var(--s-2); white-space: normal; overflow-wrap: anywhere; }
  @media (pointer: coarse) { .failed :is(.top, .actions) .btn { min-height: var(--h-touch); } }
  .repair { min-width: 0; max-width: 100%; }
  .technical pre { white-space: pre-wrap; user-select: text; margin-top: var(--s-4); padding: var(--s-4); border-radius: var(--r-sm); background: var(--c-raised); overflow-wrap: anywhere; }
  .groups { list-style: none; display: grid; gap: var(--s-4); margin: 0; padding: 0; }
  .groups li { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); min-width: 0; }
  .g-text { flex: 1 1 240px; min-width: 0; }
  .groups .why { margin-top: var(--s-1); }
  .label { font-weight: 600; }
  .count, .more { color: var(--c-faint); font-size: var(--fs-sm); }
</style>
