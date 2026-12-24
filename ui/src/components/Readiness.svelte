<script lang="ts">
  import { onMount } from 'svelte';
  import { chrome, requestUpdate } from '../lib/platform';
  import { app } from '../lib/app.svelte';
  import type { Readiness } from '../lib/types';

  let { id }: { id: string } = $props();
  let report = $state<Readiness>();
  let problem = $state('');
  let busy = $state(false);
  let skipped = $state<string[]>([]);
  const job = $derived(report?.job);
  const active = $derived(job?.state === 'waiting' || job?.state === 'downloading');
  const parts = $derived(report?.parts ?? []);
  const downloads = $derived(parts.filter(p => p.download));
  const selected = $derived(downloads.filter(p => !skipped.includes(p.id)));
  const manual = $derived(parts.filter(p => !p.download));
  const total = $derived(selected.reduce((sum, p) => sum + (p.size ?? 0), 0));
  function size(n: number | null) {
    if (!n) return 'size varies';
    return n >= 1e9 ? (n / 1e9).toFixed(1) + ' GB' : (n / 1e6).toFixed(1) + ' MB';
  }
  async function refresh(install = false) {
    if (busy) return;
    busy = true;
    problem = '';
    try {
      report = await app.client.readiness(id, install ? selected.map(p => p.id) : undefined);
    } catch (e) {
      problem = e instanceof Error ? e.message : 'Could not reach this computer. Try again.';
    } finally { busy = false; }
  }
  onMount(() => {
    void refresh();
    const timer = setInterval(() => {
      if (active && !problem) void refresh();
    }, 1200);
    return () => clearInterval(timer);
  });
</script>

<div class="readiness">
  <div role="status">
    {#if problem || report?.message}
      {problem || report?.message} {report?.step ?? ''}
      {#if report?.can_update && chrome === 'native'}
        <button class="btn" onclick={requestUpdate}>Check for Updates</button>
      {/if}
      <button class="btn sm" disabled={busy} onclick={() => refresh()}>Retry</button>
    {:else if !report}Checking what this computer can do…
    {:else if job?.state === 'waiting'}Waiting for approval on the shared computer. Open Hardware there.
    {:else if job?.state === 'downloading'}
      Downloading {job.done ? size(job.done) : '0 MB'} of {size(job.total)}
      <progress aria-label="Download progress" value={job.done} max={job.total}></progress>
    {:else if job?.message}{job.message}
    {:else if !parts.length}
      {report.tasks?.some(t => t.state === 'ready') ? 'Ready to help' : 'No supported work here'}
      {#if report.tasks?.some(t => t.state === 'unavailable')} · Some work needs another computer{/if}
    {:else if manual.length}Finish setup on {id === 'local' ? 'this' : 'the shared'} computer for {manual.map(p => p.name).join(', ')}.
    {/if}
  </div>
  {#if report && !report.message && !active}
    {#each downloads as p (p.id)}
      <label><input type="checkbox" value={p.id} checked={!skipped.includes(p.id)} disabled={busy}
        onchange={(e) => skipped = e.currentTarget.checked ? skipped.filter(i => i !== p.id) : [...skipped, p.id]} />
        {p.name} · {size(p.size)} · {p.licence}</label>
    {/each}
    {#if downloads.length}
      <button class="btn primary" disabled={busy || !selected.length} onclick={() => refresh(true)}>Download what's missing ({total ? size(total) : '0 MB'})</button>
    {/if}
    <details>
      <summary>Details</summary>
      {#each report.tasks ?? [] as task}
        <p>{task.name} · {task.state === 'ready' ? 'Ready' : task.state === 'missing' ? 'Missing ' + task.missing.map(i => parts.find(p => p.id === i)?.name).join(', ') : 'Not possible here'}</p>
      {/each}
      {#each parts as part}
        <p>{part.name} ({part.id}) · {part.licence} · {size(part.size)} {part.fix}
          {#if part.id === 'nvidia-cuda-libraries'}<a href="https://docs.nvidia.com/cuda/eula/index.html" target="_blank" rel="noreferrer">NVIDIA licence</a>{/if}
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
  progress { display: block; width: 100%; }
  @media (max-width: 600px) { button, label, summary { min-height: var(--h-touch); } }
</style>
