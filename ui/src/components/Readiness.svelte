<script lang="ts">
  import { msg } from '../lib/locale';
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { managed } from '../lib/managed.svelte';
  import { suggestions } from '../lib/noticeSources.svelte';
  import ThinBar from './ThinBar.svelte';
  import SpeechLine from './start/SpeechLine.svelte';
  import { FILTERS } from '../lib/suggest';
  import type { Readiness } from '../lib/types';
  import Icon from './Icon.svelte';

  const EULA = 'https://docs.nvidia.com/cuda/eula/index.html';
  let { id, expanded, oninstall }: { id: string; expanded?: boolean; oninstall?: () => void } = $props();
  let details = $state<HTMLDivElement>();
  let report = $state<Readiness>();
  let problem = $state('');
  let busy = $state(false);
  let skipped = $state<string[]>([]);
  let asking = $state(false);
  const job = $derived(report?.job);
  const active = $derived(['waiting', 'downloading', 'paused'].includes(job?.state ?? ''));
  const parts = $derived(report?.parts ?? []);
  const here = $derived(id === 'local');
  const speech = $derived(here && app.caps.start && parts.find(p => p.id === 'faster-whisper' && p.weights));
  const filters = $derived(parts.find(p => p.id === FILTERS && p.download));
  const downloads = $derived(parts.filter(p => p.download && p.id !== FILTERS));
  const selected = $derived(downloads.filter(p => !skipped.includes(p.id)));
  const withFilters = $derived(parts.filter(p => p === filters || (selected.includes(p) &&
    report?.tasks?.some(t => t.missing.includes(FILTERS) && t.missing.includes(p.id)))));
  const retry = $derived(job?.state === 'failed' ? job.ids ?? [] : []);
  const retryFilters = $derived(retry.includes(FILTERS));
  const retryModels = $derived(retry.length > 0 && retry.length === selected.length && selected.every(p => retry.includes(p.id)));
  const offered = $derived(here && managed.parts ? [
    ...(managed.parts.ffmpeg ? ['ffmpeg'] : []),
    ...(managed.parts.nvidia !== 'unavailable' ? ['nvidia-cuda-libraries'] : []),
  ] : []);
  /** What somebody can finish on that computer, and no button here does. */
  const finish = $derived(parts.filter(p => !p.download && p.finish && !offered.includes(p.id)));
  const total = $derived(selected.reduce((sum, p) => sum + (p.size ?? 0), 0));
  function size(n: number | null) {
    if (!n) return 'size varies';
    return n >= 1e9 ? (n / 1e9).toFixed(1) + ' GB' : (n / 1e6).toFixed(1) + ' MB';
  }
  function show(next: Readiness) {
    report = next;
    if (job?.state === 'failed') skipped = downloads.filter(p => skipped.includes(p.id) || !retry.includes(p.id)).map(p => p.id);
  }
  async function change(body: { pause: boolean } | { stop: true } | { remove: string }) {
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
  const tasks = $derived(report?.tasks ?? []);
  // As in readiness.summary, speech weights arrive on first use. A download is
  // worth offering here only if it can satisfy all the task's prerequisites.
  const can = $derived(tasks.filter(t => t.state === 'ready' || (t.state === 'missing' && t.missing.length &&
    t.missing.every(id => parts.some(p => p.id === id && p.weights)))));
  const extras = $derived(tasks.filter(t => t.state === 'missing' && t.missing.length &&
    t.missing.every(id => parts.some(p => p.id === id && p.download))));
  async function installOptions() {
    oninstall?.();
    await tick();
    details?.querySelector<HTMLElement>('.filters button, input[type="checkbox"]')?.focus();
  }
  const brief = $derived.by(() => {
    if (problem || report?.message) return msg('hardware.unavailable');
    if (!report) return msg('hardware.checking');
    if (job?.state === 'waiting') return msg('hardware.waiting');
    if (job?.state === 'paused') return msg('hardware.paused');
    if (job?.state === 'downloading') return msg('hardware.downloading', { part: job.current || msg('hardware.selected') });
    if (job?.state === 'failed') return msg('hardware.failed');
    if (can.length) return msg('hardware.can', { tasks: new Intl.ListFormat('en').format(can.slice(0, 3).map(t => t.name.toLowerCase())) });
    if (report.summary?.state === 'ready') return msg('hardware.ready');
    if (report.summary?.state === 'none') return msg('hardware.noTasks');
    if (extras.length || report.summary?.state === 'not') return msg('hardware.setup');
    return report.summary?.text || msg('hardware.unknown');
  });
  onMount(() => {
    void refresh();
    return () => { if (here && active && job) void suggestions.download(null, job); };
  });
  $effect(() => {
    const checking = report?.summary?.state === 'checking';
    if (problem || (!active && !checking && !report?.message)) return;
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, active || checking ? 1200 : 14400);
    return () => clearInterval(timer);
  });
</script>

{#if expanded !== undefined}
  <div class="brief">
    <span role="status" class:ready={report?.summary?.state === 'ready' && !problem && !active && job?.state !== 'failed'}>{brief}</span>
    {#if !expanded && oninstall && !problem && !report?.message && !active && extras.length}
      <button class="install" onclick={installOptions}>{extras.length === 1
        ? msg('hardware.installTask', { task: extras[0].name.toLowerCase() })
        : msg('hardware.installTasks', { count: extras.length })}</button>
    {/if}
  </div>
{/if}
{#if expanded !== false}
<div class="readiness" bind:this={details}>
  <div role="status">
    {#if problem || report?.message}
      {problem || report?.message} {report?.step ?? ''}
      {#if report?.can_update}
        <a class="btn" href={app.caps.first_setup ? '#/setup/updates' : '#/settings/updates'}>Check for updates</a>
      {/if}
      <button class="btn sm" disabled={busy} onclick={() => refresh()}>Retry</button>
    {:else if !report}Checking what this computer can do…
    {:else}
      {#if expanded === undefined && report.summary}<p class="sum {report.summary.state}"><Icon name={report.summary.state === 'ready' ? 'check' : 'chip'} size={14} /><span>{report.summary.text}</span></p>{/if}
      {#if job?.state === 'waiting'}Waiting for approval on the shared computer. Its owner finds the question there, under Hardware.
      {:else if job?.state === 'downloading' || job?.state === 'paused'}
        <ThinBar label="Download progress" done={job.done} total={job.total} paused={job.state === 'paused'} />
        {#if job.state === 'paused'}
          <p class="held"><Icon name="pause" size={14} /><span>{job.message} What has arrived is kept.</span></p>
        {:else if !job.total}
          <p>Downloading {job.current || 'the selected parts'}.</p>
        {:else if job.done >= job.total}
          <p>Checking the files on this computer. This can take a few minutes.</p>
        {:else}
          <p>Downloading {job.current ? job.current + ' · ' : ''}{job.done ? size(job.done) : '0 MB'} of {size(job.total)}</p>
        {/if}
      {:else if job?.state === 'done'}
        <p class="sum ready"><Icon name="check" size={14} /> Downloaded and checked. The next edit can use these parts.</p>
      {:else if job?.message}{job.message}
      {:else if finish.length}Finish setup on {here ? 'this' : 'the shared'} computer for {[...new Set(finish.map(p => p.name))].join(', ')}. {finish.length === 1 ? finish[0].fix : 'Details says how.'}
      {/if}
    {/if}
  </div>
  {#if here && finish.length && !active && app.caps.first_setup}
    <a class="btn sm" href={finish.some(p => ['ffmpeg', 'nvidia-cuda-libraries'].includes(p.id)) ? '#/setup/computers' : '#/setup/speech'}>Finish setup</a>
  {/if}
  {#if here && (job?.state === 'downloading' || job?.state === 'paused') && !problem}
    <div class="acts">
      {#if job.manual || (job.state === 'downloading' && (!job.total || job.done < job.total))}
        <button class="btn sm" disabled={busy} onclick={() => change({ pause: !job.manual })}>{job.manual ? 'Resume' : 'Pause'}</button>
      {/if}
      <button class="btn sm ghost" disabled={busy} onclick={() => change({ stop: true })}>Cancel</button>
    </div>
  {/if}
  {#if report && !report.message && !active}
    {#if job?.state === 'failed' && !retry.length && downloads.length}
      <p>Rushes could not tell what to retry, so please choose the parts again.</p>
    {/if}
    {#each parts.filter(p => p !== speech && !p.finish && !p.download && p.fix && !offered.includes(p.id)) as p (p.id)}
      <p><b>{p.name}</b> {p.fix}</p>
    {/each}
    {#if speech}<SpeechLine hardware take="" profile="talking-head" one={false} />{/if}
    {#if filters}
      <section class="extra filters" data-testid="graphics-filters">
        <p class="what"><b>Graphics filters</b> Smooth skin and blur the background on this computer's graphics card instead of its processor, also for paired devices. PyTorch, {filters.licence}. {#if filters.licence.includes('NVIDIA')}<a href={EULA} target="_blank" rel="noreferrer">NVIDIA licence</a>{/if}</p>
        <button class="btn" disabled={busy} onclick={() => refresh(withFilters.map(p => p.id))}>{retryFilters ? 'Try again' : 'Add graphics filters'} ({size(withFilters.reduce((n, p) => n + (p.size ?? 0), 0))})</button>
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
      <button class="btn primary" disabled={busy || !selected.length} onclick={() => refresh(selected.map(p => p.id))}>{retryModels ? 'Try again' : "Download what's missing"} ({total ? size(total) : '0 MB'})</button>
    {/if}
    <details open={job?.state === 'failed'}>
      <summary>{expanded ? msg('hardware.tasks') : 'Details'}</summary>
      {#each tasks as task}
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
{/if}

<style>
  .brief { display: grid; min-width: 0; overflow-wrap: anywhere; }
  .brief .ready { color: var(--c-success); }
  .install { background: none; border: 0; padding: 0; font-size: var(--fs-sm); color: var(--c-muted); text-align: start; text-decoration: underline; text-underline-offset: 3px; cursor: pointer; }
  .install:hover { color: var(--c-text); }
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
  @media (max-width: 600px) { button, label, summary { min-height: var(--h-touch); } }
</style>
