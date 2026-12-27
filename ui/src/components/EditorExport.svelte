<script lang="ts">
  import { tick } from 'svelte';
  import { ApiError } from '../lib/api';
  import { app } from '../lib/app.svelte';
  import { bytes, fileName, fileUrl } from '../lib/outputs';

  let { take, profile }: { take: string; profile: string } = $props();
  type Plan = { steps: string[]; limits: string[]; missing: string[]; withheld: string[] };
  type Saved = Plan & { file: string; size: number };
  const editors = { premiere: 'Premiere Pro', resolve: 'DaVinci Resolve', fcp: 'Final Cut Pro', kdenlive: 'Kdenlive' };
  const endpoint = $derived(`api/takes/${encodeURIComponent(take)}/export`);
  let expanded = $state(false);
  let picker: HTMLSelectElement;
  let format = $state('premiere');
  let plan = $state<Plan | null>(null);
  let saving = $state(false);
  let progress = $state<{ done: number; total: number } | null>(null);
  let saved = $state<Saved | null>(null);
  let error = $state('');

  export async function open() {
    expanded = true;
    await tick();
    picker.focus();
  }

  function explain(e: unknown) {
    if (e instanceof ApiError && e.envelope?.error) return [e.message, e.fix].join(' ');
    return 'Could not reach the export service. Check the connection and try again.';
  }

  async function check() {
    const choice = format;
    plan = saved = null;
    error = '';
    try {
      const result = await app.client.get<Plan>(endpoint, { profile, format });
      if (choice === format) plan = result;
    } catch (e) {
      if (choice === format) error = explain(e);
    }
  }

  async function save() {
    if (saving || !plan) return;
    saving = true;
    saved = progress = null;
    error = '';
    const query = { profile, format };
    const url = endpoint;
    const timer = setInterval(async () => {
      try {
        const p = await app.client.get<{ done: number; total: number }>(url, { ...query, progress: 1 });
        if (saving && p.total) progress = p;
      } catch { /* the export request reports any failure */ }
    }, 700);
    try {
      saved = await app.client.post<Saved>(url, { format }, { profile });
      plan = saved;
      const a = document.createElement('a');
      a.href = fileUrl(app.client, take, profile, saved.file, true);
      a.download = fileName(saved.file);
      document.body.append(a);
      a.click();
      a.remove();
    } catch (e) {
      plan = null;
      error = explain(e);
    } finally {
      clearInterval(timer);
      saving = false;
    }
  }
</script>

<details bind:open={expanded} ontoggle={(e) => { if (e.currentTarget.open && !saving && !saved) void check(); }}>
  <summary>Continue in another editor</summary>
  <div class="handoff">
    <div class="options">
      <div class="actions">
        <select bind:this={picker} aria-label="Editor" value={format} disabled={saving} onchange={(e) => { format = e.currentTarget.value; void check(); }}>
          {#each Object.entries(editors) as [id, name]}<option value={id}>{name}</option>{/each}
        </select>
        <button class="btn primary" disabled={saving || !plan} onclick={save}>Save project</button>
      </div>
      <div role="status">
        {#if saving}
          {#if progress}
            Packing file {progress.done + 1} of {progress.total}
            <progress aria-label="Files packed" value={progress.done} max={progress.total}></progress>
          {:else}
            Preparing the timeline and media…
            <progress aria-label="Preparing the project"></progress>
          {/if}
        {:else if saved}
          Ready to save again · <a href={fileUrl(app.client, take, profile, saved.file, true)} download={fileName(saved.file)}>{fileName(saved.file)}</a> ({bytes(saved.size)})
        {:else if !plan && !error}
          Checking the project…
        {/if}
      </div>
      {#if error}
        <p role="alert">{error}</p>
        <button class="btn sm" onclick={check}>Check again</button>
      {:else if plan}
        {#if plan.missing.length}<p class="warning">Missing files to relink in the editor — {plan.missing.join(', ')}</p>{/if}
        {#if plan.withheld.length}<p class="warning">Rushes could not remove private recording details from {plan.withheld.join(', ')}. Relink the originals in the editor.</p>{/if}
        <p>{plan.limits.join(' ')}</p>
      {/if}
    </div>
    {#if plan}
      <ol>{#each plan.steps as step}<li>{step}</li>{/each}</ol>
    {/if}
  </div>
</details>

<style>
  details { flex: none; padding: 0 var(--s-6); border-top: 1px solid var(--c-line); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  summary { padding: var(--s-4) 0; font-size: var(--fs-md); font-weight: 550; cursor: pointer; }
  .handoff { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 21rem), 1fr)); gap: var(--s-6); padding-bottom: var(--s-5); line-height: 1.5; }
  .actions { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3); }
  select { max-width: 100%; }
  p, [role=status]:not(:empty) { margin: var(--s-3) 0 0; }
  p { color: var(--c-muted); }
  .warning, [role=alert] { color: var(--c-warning); }
  [role=alert] { margin-bottom: var(--s-3); }
  ol { margin: 0; padding-left: 1.4em; }
  li + li { margin-top: var(--s-2); }
  progress { display: block; margin-top: var(--s-2); width: 100%; }
  @media (min-width: 1100px) { details { max-height: 45%; overflow: auto; } }
  @media (pointer: coarse) { summary, select, button { min-height: var(--h-touch); } }
</style>
