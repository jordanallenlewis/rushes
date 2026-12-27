<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { tick } from 'svelte';
  import type { RunSummary, RemedyAction } from '../lib/runState';
  import { costLine, failureMeta } from '../lib/runState';
  import { shell } from '../lib/shell.svelte';
  import type { Session } from '../lib/session.svelte';
  import { type RunView } from '../lib/runModel';
  import Icon from './Icon.svelte';

  let {
    s, projectName, onupdate, ondetails, expanded, oncancel, onanswer, oncontrol, summary, detailsOpen = false, allSigned = false, busy = false,
    ontoggle, onremedy, onsign, onboard, onreview, onoutputs, onresume, master = false, changed = false, onretry, readOnly = false,
  }: {
    onupdate?: () => void; ondetails?: () => void; expanded?: boolean;
    s?: Session; projectName?: string; oncancel?: () => void; onanswer?: () => void;
    oncontrol?: () => void; summary: RunSummary; run: RunView; lastSecs: Record<string, number>; detailsOpen?: boolean; allSigned?: boolean; busy?: boolean;
    ontoggle: () => void; onremedy: (action: RemedyAction) => void; onsign: () => void; onboard?: () => void; onreview: () => void;
    onoutputs: () => void; onresume: () => void;
    master?: boolean; changed?: boolean; onretry?: () => void;
    /** #352: the run's profile is not installed here: nothing here re-runs or signs it */
    readOnly?: boolean;
  } = $props();
  const finalCheck = $derived(!!summary.failure?.checks);
  const main = $derived(!s || app.route.view === 'edit');
  const pending = $derived(s?.unbuilt ?? 0);
  const estimate = $derived(Math.max(s?.previewSeconds ?? 0, s?.edits.view?.waiting?.seconds ?? 0));
  const changes = $derived(pending + (pending === 1 ? ' change' : ' changes') + ' not in the video yet.' +
    (estimate > 0 ? ' About ' + (estimate < 45 ? Math.ceil(estimate) + ' s.' : Math.round(estimate / 60) + ' min.') : ''));
  const watch = $derived(finalCheck && master);
  const repair = $derived(summary.failure?.repair);
  const progress = $derived(summary.progress);
  const going = $derived(['running', 'paused', 'starting'].includes(summary.kind));
  const unmade = $derived(summary.kind === 'done' && !!s?.applying && !s.applyingNow);
  const fresh = $derived(summary.kind === 'done' && !unmade && s?.ready != null);
  const title = $derived.by(() => {
    if (going || summary.needsYou) return summary.headline;
    if (unmade) return 'Your change is saved. The video was not made.';
    if (summary.failure) return s?.applying ? 'Your change is saved. ' + summary.headline : summary.headline;
    if (pending) return changes;
    if (shell.doing && summary.kind === 'idle') return shell.doing;
    if (!main && master && summary.kind === 'done' && !summary.checks?.length) return 'Your video is ready';
    if (fresh) return 'New video ready' + (s?.ready ? ` · ${s.ready} change${s.ready === 1 ? '' : 's'}` : '');
    if (s?.board?.doc && summary.kind === 'idle') return 'Storyboard';
    if (s && summary.kind === 'idle' && (!s.runKnown || (!s.run.run && s.conn !== 'norun'))) return 'Loading…';
    return summary.kind === 'done' ? 'Ready' : summary.headline;
  });
  const why = $derived(unmade ? s?.renderError : summary.needsYou?.covers ?? summary.failure?.why);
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

<section class="status-strip {summary.kind}" class:run={app.route.view === 'edit'}>
  <div class="top" role="status">
    <div class="line">
      {#if summary.kind === 'running' || summary.kind === 'starting' || summary.kind === 'failed'}<span class="status-pill">{summary.pill.label}</span>{/if}
      <h1 class="num" role={summary.failure ? 'alert' : undefined} title={title}>{title}{#if !unmade && summary.checks?.length}{title.endsWith('.') ? ' ' : '. '}<a
        href={`#/take/${encodeURIComponent(s?.take ?? '')}/${encodeURIComponent(s?.profile ?? '')}/export`}
        onclick={() => { if (s) s.openChecks = true; }}>{summary.pill.label.slice('Ready. '.length)}</a>{/if}</h1>
      {#if why && !(detailsOpen && summary.failure)}<span class="why" title={why}>{why}</span>{/if}
    </div>
    {#if pending && going}<span class="effect">{changes}</span>{/if}
    {#if ondetails && !summary.failure}<button class="btn ghost" aria-expanded={expanded} onclick={ondetails}>Details</button>{/if}
    {#if pending && !s?.board && onupdate && !readOnly}
      <button class="btn" class:primary={!going && (!main || (!unmade && !summary.failure && !summary.needsYou && summary.kind !== 'stopped'))} data-command="review.apply" title={s?.preview || changes}
        disabled={busy || s?.conflict || s?.applyingNow || s?.starting || shell.slots.blocked || (going && (!app.caps.live_edit || !s?.proposed))} onclick={onupdate}>{s?.edits.view?.waiting?.approve ? 'Approve and update video' : 'Update video'}</button>
    {/if}
    {#if s?.conflict}<button class="btn" onclick={() => s?.loadTheirs()}>Load theirs</button>{/if}
    {#if onanswer}<button class="btn" onclick={onanswer}>Answer</button>{/if}
    {#if going}
      {#if summary.eta.text}<span class="eta num">{summary.eta.text.charAt(0).toLowerCase()}{summary.eta.text.slice(1)}</span>{/if}
      {#if oncontrol}<button class="btn primary going" aria-disabled={busy} onclick={() => !busy && oncontrol?.()}><Icon name={summary.kind === 'paused' ? 'play' : app.caps.pause === false ? 'stop' : 'pause'} />{summary.kind === 'paused' ? 'Resume' : app.caps.pause === false ? 'Cancel' : 'Pause'}</button>{/if}
      {#if summary.kind === 'paused' && oncancel}<button class="btn ghost" aria-disabled={busy} onclick={() => !busy && oncancel?.()}>Cancel</button>{/if}
    {:else if unmade && !readOnly}
      <button class="btn" class:primary={main} disabled={busy} onclick={onretry}>Try again</button>
    {:else if fresh && s && !pending && app.route.view !== 'export'}
      {#if s.ready}<button class="btn ghost" onclick={() => { if (s) s.compare = true; onreview(); }}>Compare with before</button>{/if}
      <button class="btn primary" onclick={onoutputs}>Watch video</button>
      <button class="btn ghost icon" aria-label="Dismiss new video" onclick={() => { if (s) s.ready = null; }}><Icon name="x" /></button>
    {:else if summary.kind === 'done' && main && s && master && !pending && !s.board}
      <button class="btn primary" onclick={onoutputs}>Watch video</button>
    {:else if summary.kind === 'done' && !s}
      <button class="btn" class:primary={main} onclick={allSigned ? onoutputs : onreview}>{allSigned ? 'Export' : 'Review'}</button>
    {:else if summary.kind === 'stopped' && !readOnly}
      <button class="btn" class:primary={main} disabled={busy} onclick={onresume}>Resume</button>
    {:else if summary.kind === 'needs-you' && summary.needsYou && !readOnly}
      {#if summary.needsYou.next === 'sign'}<button class="btn" class:primary={main} disabled={busy} onclick={onsign}>Sign off the {summary.needsYou.group}</button>
      {:else if summary.needsYou.next === 'build'}<button class="btn" class:primary={main} disabled={busy} onclick={onresume}>Build</button>
      {:else if !s?.board}<button class="btn" class:primary={main} onclick={onboard}>Review parts</button>{/if}
    {:else if summary.failure}
      <button class="btn ghost" aria-expanded={detailsOpen} onclick={ontoggle}>Details</button>
      {#if detailsOpen && (summary.failure.remedy || finalCheck)}<!-- repair actions below -->
      {:else if summary.failure.remedy && !readOnly}
        <button class="btn" class:primary={main} disabled={busy || summary.finishing} onclick={() => onremedy(summary.failure!.remedy!.primary)}>{summary.failure.remedy.primary.label}</button>
      {:else if finalCheck}
        <button class="btn" class:primary={main} onclick={onreview}>Review the edit</button>
      {:else if !readOnly}
        <button class="btn" class:primary={main} disabled={busy || summary.finishing} onclick={onretry}>Try again</button>
      {/if}
    {/if}
  </div>
  {#if going}
    <div class="meter" role="progressbar" aria-label="Edit progress" aria-valuenow={progress == null ? undefined : Math.round(progress * 100)}><i style:width={(progress ?? 0) * 100 + '%'}></i></div>
  {/if}
  {#if detailsOpen && summary.kind === 'failed' && summary.failure}
    <div class="block">
    {#if projectName}<p class="project-name">{projectName}</p>{/if}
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
        {#if watch}<button class="btn" class:primary={main} onclick={onoutputs}><Icon name="play" />Watch the video</button>{/if}
        {#if summary.failure.remedy && !readOnly}
          <button class="btn" class:primary={main && !watch} disabled={busy || summary.finishing} onclick={() => onremedy(summary.failure!.remedy!.primary)}><Icon name="rerun" />{summary.failure.remedy.primary.label}</button>
          {#if summary.failure.remedy.fallback}<button class="btn" disabled={busy || summary.finishing} onclick={() => onremedy(summary.failure!.remedy!.fallback!)}>{summary.failure.remedy.fallback.label}</button>{/if}
        {:else if repair}
          <details class="repair">
            <summary class="btn" class:primary={main && !watch}>See the repair step</summary>
            <p class="why">{repair.fix ?? repair.command}</p>
          </details>
        {:else if finalCheck}
          <button class="btn" class:primary={main && !watch} onclick={onreview}>Review the edit</button>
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
  {:else if projectName && ondetails && expanded && !summary.failure}
    <p class="project-name">{projectName}</p>
  {/if}
</section>

<style>
  .status-strip { flex: none; position: relative; min-width: 0; border-bottom: 1px solid var(--c-line); }
  .project-name { overflow-wrap: anywhere; font-weight: 600; margin-block: var(--s-4); }
  .status-strip > .project-name { padding-inline: var(--s-4); }
  .top { display: flex; align-items: center; gap: var(--s-4); height: calc(var(--h-md) - 1px); padding-inline: var(--s-5); }
  .line { flex: 1; display: flex; align-items: baseline; min-width: 0; white-space: nowrap; overflow: hidden; }
  .line a { color: var(--c-text); overflow: hidden; text-overflow: ellipsis; }
  h1 { flex: none; max-width: 100%; font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 600; }
  .run h1, .done h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); }
  .top .btn { flex: none; min-height: var(--h-sm); height: var(--h-sm); }
  .top .btn:focus-visible { outline-offset: -3px; }
  .status-pill, .effect, .eta, .why { color: var(--c-muted); font-size: var(--fs-sm); }
  .status-pill { margin-right: var(--s-4); }
  .line .why { margin-left: var(--s-4); margin-top: 0; }
  h1, .line .why, .effect { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .meter { position: absolute; inset: auto 0 0; height: 2px; background: var(--c-line); }
  .meter i { display: block; height: 100%; background: var(--c-text); }
  .block { max-height: 50dvh; overflow: auto; }
  @media (pointer: coarse) {
    .top { height: calc(var(--h-touch) + 4px); padding-block: 2px; }
    .top .btn { min-height: var(--h-touch); min-width: var(--h-touch); }
  }
  @media (max-width: 760px) {
    .top { flex-wrap: wrap; min-height: calc(var(--h-touch) + 4px); height: auto; gap: 0 var(--s-3); padding-inline: var(--s-4); align-content: center; }
    .line { flex: 1 0 12em; min-height: var(--h-md); align-items: center; }
    .top .btn { height: auto; padding-inline: var(--s-3); max-width: 60%; white-space: normal; }
    .eta, .effect { flex: 1; min-width: 0; }
    .eta { line-height: var(--lh-sm); }
    .effect { white-space: normal; }
    .failed .status-pill, .run .status-pill { display: none; }
    .run:not(.done) .line { flex-basis: 100%; }
    .run h1 { white-space: normal; overflow-wrap: anywhere; }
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
