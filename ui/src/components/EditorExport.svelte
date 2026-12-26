<script lang="ts">
  import { onDestroy } from 'svelte';
  import { ApiError } from '../lib/api';
  import { app } from '../lib/app.svelte';
  import { bytes, fileUrl } from '../lib/outputs';

  let { take, profile }: { take: string; profile: string } = $props();
  const editors = { resolve: 'DaVinci Resolve', premiere: 'Premiere Pro', fcp: 'Final Cut Pro', kdenlive: 'Kdenlive' };
  type Check = { limits: string[]; missing: string[]; steps: string[]; blocked: string | null };
  type Saved = { file: string; size: number; missing: string[]; withheld: string[] };
  type Progress = { done: number; total: number };

  let open = $state(false);
  let format = $state('resolve');
  let check = $state<Check | null>(null);
  let saved = $state<Saved | null>(null);
  let busy = $state(false);
  let progress = $state<Progress | null>(null);
  let error = $state('');
  const path = $derived(`api/takes/${encodeURIComponent(take)}/export`);
  let active = true;
  let timer: ReturnType<typeof setInterval> | undefined;
  onDestroy(() => { active = false; clearInterval(timer); });

  function explain(e: unknown) {
    return e instanceof ApiError && e.envelope ? [e.message, e.fix].filter(Boolean).join(' ') : 'Could not reach the export service. Check the connection and try again.';
  }

  $effect(() => {
    if (!open) return;
    const controller = new AbortController();
    const signal = controller.signal;
    saved = null;
    check = null;
    error = '';
    app.client.request<Check>('GET', path, { profile, format }, undefined, signal)
      .then((result) => { if (!signal.aborted) check = result; })
      .catch((e) => { if (!signal.aborted) error = explain(e); });
    return () => controller.abort();
  });

  async function save() {
    if (busy || !check || check.blocked) return;
    busy = true;
    progress = saved = null;
    error = '';
    const query = { profile, format };
    timer = setInterval(async () => {
      try {
        const count = await app.client.get<Progress>(path, { ...query, progress: 1 });
        if (busy && active && count.total) progress = count;
      } catch { /* The save request reports any failure. */ }
    }, 750);
    try {
      const result = await app.client.post<Saved>(path, {}, query);
      if (!active) return;
      saved = result;
      const a = document.createElement('a');
      a.href = fileUrl(app.client, take, profile, result.file, true);
      a.download = result.file;
      document.body.append(a);
      a.click();
      a.remove();
    } catch (e) {
      error = explain(e);
    } finally {
      clearInterval(timer);
      busy = false;
    }
  }
</script>

<details bind:open>
  <summary>Continue in another editor</summary>
  <div class="line">
    <label>Editor
      <select bind:value={format} disabled={busy}>
        {#each Object.entries(editors) as [id, name]}<option value={id}>{name}</option>{/each}
      </select>
    </label>
    <button class="btn primary sm" disabled={busy || !check || !!check.blocked} onclick={save}>Save project zip</button>
  </div>
  <div aria-live="polite">
    {#if busy}
      {#if progress}
        <progress aria-label="Packing files" max={progress.total} value={progress.done}></progress>
        {progress.done} of {progress.total} files
      {:else}
        <progress aria-label="Preparing project"></progress> Preparing the project…
      {/if}
    {:else if saved}
      <a href={fileUrl(app.client, take, profile, saved.file, true)} download={saved.file}>Save again ({bytes(saved.size)})</a>
      {#if saved.withheld.length}<p>Rushes could not remove recording details from these files. Relink the originals after import. {saved.withheld.join(', ')}</p>{/if}
    {:else if !check && !error}
      Checking the edit…
    {/if}
    {#if error}<p role="alert">{error}</p>{/if}
    {#if check?.blocked}
      <p>{check.blocked}</p>
    {:else if check}
      {#if (saved?.missing ?? check.missing).length}
        <p>Missing files — {(saved?.missing ?? check.missing).join(', ')}. Relink them after import.</p>
      {/if}
      <ol>{#each check.steps as step}<li>{step}</li>{/each}</ol>
      <strong>What to check after import</strong>
      <ul>{#each check.limits as limit}<li>{limit}</li>{/each}</ul>
    {/if}
  </div>
</details>

<style>
  details { padding: 10px 16px; border-top: 1px solid var(--c-line); overflow: auto; max-height: 40vh; flex: none; font-size: 13px; line-height: 1.5; overflow-wrap: anywhere; }
  summary { cursor: pointer; font-weight: 600; }
  .line, label { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .line { margin: 12px 0; }
  select { padding: 5px 8px; background: var(--c-bg); color: inherit; border: 1px solid var(--c-line); border-radius: 5px; }
  ul, ol { padding-left: 20px; margin: 8px 0; }
  progress { vertical-align: middle; }
</style>
