<script lang="ts">
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { chrome, requestGraphicsInstall } from '../lib/platform';
  import { FILTERS } from '../lib/suggest';
  import type { Readiness } from '../lib/types';
  import Icon from './Icon.svelte';

  const EULA = 'https://docs.nvidia.com/cuda/eula/index.html';
  let { id }: { id: string } = $props();
  let report = $state<Readiness>();
  let problem = $state('');
  let busy = $state(false);
  let skipped = $state<string[]>([]);
  let asking = $state(false);
  const job = $derived(report?.job);
  const active = $derived(['waiting', 'downloading', 'paused'].includes(job?.state ?? ''));
  const parts = $derived(report?.parts ?? []);
  const here = $derived(id === 'local');
  const filters = $derived(parts.find(p => p.id === FILTERS && p.download));
  /** Skin smoothing also needs its two face models: one button brings all of it. */
  const withFilters = $derived(parts.filter(p => p.download && report?.tasks?.some(t => t.missing.includes(FILTERS) && t.missing.includes(p.id))));
  const downloads = $derived(parts.filter(p => p.download && p.id !== FILTERS));
  const selected = $derived(downloads.filter(p => !skipped.includes(p.id)));
  const retry = $derived(job?.state === 'failed' ? job.ids ?? [] : []);
  const retryFilters = $derived(retry.includes(FILTERS));
  const retryModels = $derived(retry.length > 0 && retry.length === selected.length && selected.every(p => retry.includes(p.id)));
  const nvidia = $derived(here && chrome === 'native' ? parts.find(p => p.id === 'nvidia-cuda-libraries') : undefined);
  /** What somebody can finish on that computer, and no button here does. */
  const finish = $derived(parts.filter(p => !p.download && p.finish && p !== nvidia));
  const total = $derived(selected.reduce((sum, p) => sum + (p.size ?? 0), 0));
  function size(n: number | null) {
    if (!n) return 'size varies';
    return n >= 1e9 ? (n / 1e9).toFixed(1) + ' GB' : (n / 1e6).toFixed(1) + ' MB';
  }
  function show(next: Readiness) {
    report = next;
    if (job?.state === 'failed') skipped = downloads.filter(p => !retry.includes(p.id)).map(p => p.id);
  }
  async function change(body: { stop: true } | { remove: string }) {
    busy = true;
    problem = '';
    try {
      show(await app.client.changeParts(body));
      asking = false;
    } catch (e) {
      problem = e instanceof Error ? e.message : 'That did not work. Try again.';
    } finally { busy = false; }
  }
  async function refresh(install?: string[]) {
    if (busy) return;
    busy = true;
    problem = '';
    try {
      show(await app.client.readiness(id, install));
    } catch (e) {
      problem = e instanceof Error ? e.message : 'Could not reach this computer. Try again.';
    } finally { busy = false; }
  }
  onMount(() => {
    void refresh();
    let ticks = 0;
    const timer = setInterval(() => {
      if (problem || document.hidden) return;
      // one that is off or has another version is asked again now and then: it may be back
      if (active || (report?.message && ++ticks % 12 === 0)) void refresh();
    }, 1200);
    return () => clearInterval(timer);
  });
</script>

<div class="readiness">
  <div role="status">
    {#if problem || report?.message}
      {problem || report?.message} {report?.step ?? ''}
      {#if report?.can_update}
        <a class="btn" href="#/settings/updates">Check for updates</a>
      {/if}
      <button class="btn sm" disabled={busy} onclick={() => refresh()}>Retry</button>
    {:else if !report}Checking what this computer can do…
    {:else}
      {#if report.summary}<p class="sum {report.summary.state}"><Icon name={report.summary.state === 'ready' ? 'check' : 'chip'} size={14} /><span>{report.summary.text}</span></p>{/if}
      {#if job?.state === 'waiting'}Waiting for approval on the shared computer. Its owner finds the question there, under Hardware.
      {:else if job?.state === 'downloading' || job?.state === 'paused'}
        {#if job.state === 'paused'}<p class="held"><Icon name="warn" size={14} /><span>{job.message} What has arrived is kept.</span></p>
        {:else}Downloading {job.done ? size(job.done) : '0 MB'} of {size(job.total)}{/if}
        <progress aria-label="Download progress" value={job.done} max={job.total}></progress>
        {#if here && job.state === 'downloading' && job.done >= job.total}Checking it on this computer. This can take a few minutes.{/if}
      {:else if job?.message}{job.message}
      {:else if finish.length}Finish setup on {here ? 'this' : 'the shared'} computer for {finish.map(p => p.name).join(', ')}. {finish.length === 1 ? finish[0].fix : 'Details says how.'}
      {/if}
    {/if}
  </div>
  {#if here && (job?.state === 'downloading' || job?.state === 'paused') && !problem}
    <button class="btn sm" disabled={busy} onclick={() => change({ stop: true })}>Stop</button>
  {/if}
  {#if report && !report.message && !active}
    {#if job?.state === 'failed' && !retry.length && downloads.length}
      <p>Rushes could not tell what to retry, so please choose the parts again.</p>
    {/if}
    {#if nvidia}
      <section class="extra">
        <p class="what"><b>NVIDIA support</b> Runs the models on this computer's graphics card. The files come from NVIDIA, under <a href={EULA} target="_blank" rel="noreferrer">NVIDIA's own licence</a>.</p>
        <button class="btn" onclick={requestGraphicsInstall}>Install NVIDIA support{nvidia.size ? ` (${size(nvidia.size)})` : ''}</button>
      </section>
    {/if}
    {#if filters}
      {@const batch = retryFilters ? parts.filter(p => retry.includes(p.id)) : withFilters}
      <section class="extra" data-testid="graphics-filters">
        <p class="what"><b>Graphics filters</b> Smooth skin and blur the background on this computer's graphics card instead of its processor, also for paired devices. PyTorch, {filters.licence}. {#if filters.licence.includes('NVIDIA')}<a href={EULA} target="_blank" rel="noreferrer">NVIDIA licence</a>{/if}</p>
        <button class="btn" disabled={busy} onclick={() => refresh(retryFilters ? retry : batch.map(p => p.id))}>{retryFilters ? 'Try again' : 'Add graphics filters'} ({size(batch.reduce((n, p) => n + (p.size ?? 0), 0))})</button>
      </section>
    {/if}
    {#each report.added ?? [] as a (a.id)}
      <section class="extra" data-testid="added-{a.id}">
        <p class="what"><b>{a.name}</b> {asking ? 'Skin smoothing and background blur then run on the processor.' : 'Added. Skin smoothing and background blur can use this graphics card.'}</p>
        {#if asking}
          <div class="acts"><button class="btn danger" disabled={busy} onclick={() => change({ remove: a.id })}>Remove them</button><button class="btn" disabled={busy} onclick={() => (asking = false)}>Keep them</button></div>
        {:else}<button class="btn ghost" onclick={() => (asking = true)}>Remove</button>{/if}
      </section>
    {/each}
    {#each downloads as p (p.id)}
      <label><input type="checkbox" value={p.id} checked={!skipped.includes(p.id)} disabled={busy}
        onchange={(e) => skipped = e.currentTarget.checked ? skipped.filter(i => i !== p.id) : [...skipped, p.id]} />
        <span>{p.does ?? p.name}<small>{p.does ? `${p.name} · ` : ''}{size(p.size)} · {p.licence}</small></span></label>
    {/each}
    {#if downloads.length}
      <button class="btn primary" disabled={busy || !selected.length} onclick={() => refresh(retryModels ? retry : selected.map(p => p.id))}>{retryModels ? 'Try again' : "Download what's missing"} ({total ? size(total) : '0 MB'})</button>
    {/if}
    <details>
      <summary>Details</summary>
      {#each report.tasks ?? [] as task}
        <p>{task.name} · {task.state === 'ready' ? 'Ready' : task.state === 'missing' ? 'Missing ' + task.missing.map(i => parts.find(p => p.id === i)?.name).join(', ') : 'Not possible here'}</p>
      {/each}
      {#each parts as part}
        <p>{part.name} ({part.id}){part.does ? `: ${part.does[0].toLowerCase()}${part.does.slice(1)}` : ''} · {part.licence} · {size(part.size)} {part.fix}
          {#if part.id === 'nvidia-cuda-libraries'}<a href={EULA} target="_blank" rel="noreferrer">NVIDIA licence</a>{/if}
        </p>
      {/each}
      <button class="btn sm" disabled={busy} onclick={() => refresh()}>Check again</button>
    </details>
  {/if}
</div>

<style>
  .readiness { display: grid; gap: var(--s-2); padding-block: var(--s-3); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  label { display: flex; align-items: center; gap: var(--s-2); min-height: var(--h-md); }
  button { justify-self: start; white-space: normal; height: auto; min-height: var(--h-md); }
  summary, label { cursor: pointer; }
  details, p { color: var(--c-muted); margin-top: var(--s-2); }
  .sum, .held { display: flex; align-items: start; gap: var(--s-3); margin: 0; }
  .sum { color: var(--c-text); }
  .sum.ready :global(svg) { color: var(--c-success); }
  .held { color: var(--c-warning); }
  .sum :global(svg), .held :global(svg) { flex: none; margin-top: 2px; }
  label small { display: block; color: var(--c-muted); font-size: inherit; }
  .extra { display: grid; gap: var(--s-2); padding-block: var(--s-2); }
  .extra .what { margin: 0; max-width: 68ch; }
  .extra b { display: block; color: var(--c-text); }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-2); }
  progress { display: block; width: 100%; }
  @media (max-width: 600px) { button, label, summary { min-height: var(--h-touch); } }
</style>
