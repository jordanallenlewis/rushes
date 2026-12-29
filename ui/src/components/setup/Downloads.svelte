<script lang="ts">
  import { app } from '../../lib/app.svelte';
  import { downloads as queue } from '../../lib/setupDownloads.svelte';
  import { amount } from '../../lib/localModels';
  import { managed } from '../../lib/managed.svelte';
  import ThinBar from '../ThinBar.svelte';

  let { summary = false, speech = false, tasks = false }: { summary?: boolean; speech?: boolean; tasks?: boolean } = $props();
  let confirming = $state(false);
  const plan = $derived(summary || speech);
  const bar = $derived(queue.bar);
  const paused = $derived(bar.items.some(t => t.resume));
  const waiting = $derived(bar.items.some(t => t.state === 'waiting'));
  const canPause = $derived(bar.items.some(t => t.pause));
  const checking = $derived(bar.items.length > 0 && bar.items.every(t => ['testing', 'passed', 'failed', 'checking'].includes(t.state) || (t.size > 0 && t.done >= t.size)));
  const progressLabel = $derived(paused ? 'Paused' : waiting ? 'Waiting for approval' : queue.paused ? 'Waiting' : checking ? 'Checking' : 'Downloading');
  const status = $derived(queue.problem || queue.failures[0]?.message);
  const someMissing = $derived(queue.rows.blocked.length > 0);
  const unavailable = $derived(someMissing && !queue.bytes && !queue.rows.selected.length);
  const packages = $derived(queue.advice?.packages);
  const unknown = $derived(queue.desktop?.part === 'ffmpeg' && queue.desktop.state === 'downloading' && !queue.desktop.total);
  $effect(() => {
    if (!plan && app.caps.local_models) return queue.observe();
  });
</script>

{#snippet devices()}
  {#each queue.rows.groups as d (d.id)}
    {#if !d.online}
      <p>{d.name} is offline. Its readings are out of date.</p>
    {:else}
      <div class="group">
        <div class="line"><strong>{d.name}</strong><span class="num">{amount(d.disk)} needed</span></div>
        {#each d.rows as { title, option: o } (title)}
          <div class="part">
            <div class="line"><span>{title}</span><span class="num">{o.installed ? 'Installed' : amount(o.extra)}</span></div>
            <p>{o.name} · {o.licence} · {o.source || (o.engine === 'asr/faster-whisper' ? 'Hugging Face' : 'Rushes catalogue')}</p>
            {#if speech}<p>{o.reason}</p>{/if}
          </div>
        {/each}
        {#if d.short}<p class="warn">Free another {amount(d.short)} on {d.name} or choose fewer tools.</p>{/if}
      </div>
    {/if}
  {/each}
  {#if someMissing}
    <div class="group">
      {#if queue.rows.missing.length && packages}
        <strong>Install the missing tools</strong>
        <p>Run this in {packages.location}. Keep any other extras you use.</p>
        <code>{packages.command}</code>
        <p>Restart Rushes to use them. You can play the example now.</p>
      {/if}
      {#each queue.rows.unavailable as why}<p>{why}</p>{/each}
      <details>
        <summary>Unavailable jobs · {queue.rows.blocked.length}</summary>
        {#each queue.rows.blocked as item}<p>{item.title}</p>{/each}
      </details>
      <button class="btn sm" onclick={() => queue.refresh()}>Check again</button>
    </div>
  {/if}
  {#if queue.desktop?.part === 'ffmpeg'}
    <p>FFmpeg · GPL · {queue.desktop.message}</p>
  {:else if managed.parts?.ffmpeg}
    <p>FFmpeg is missing. Choose Computers to install it.</p>
  {/if}
{/snippet}

{#if plan && app.caps.local_models}
  <section class="plan" aria-label="Download estimate">
    {#if queue.checking}
      <p role="status">Checking what fits on each computer…</p>
    {:else if queue.advice}
      {#if speech}{@render devices()}{/if}
      <div class="line estimate">
        <strong>{queue.bytes ? queue.size + ' to download' : unknown ? 'Checking the download size…' : unavailable ? 'Some tools are missing' : someMissing ? 'Some tools are unavailable' : 'No download needed'}</strong>
        {#if queue.offline && queue.bytes}
          <span>Offline · You can play the example.</span>
        {:else if queue.metered && queue.bytes}
          <span>Waiting for an unmetered connection.</span>
        {:else if !unknown && !unavailable}
          <span>{queue.estimate} including the test</span>
        {/if}
      </div>
      {#if !speech}
        <details class="included">
          <summary>{unavailable && packages ? 'How to install the missing tools' : 'See what’s included'}</summary>
          {@render devices()}
          {#if queue.bytes}<p>Estimated at 10 MB per second, plus about 35 seconds to install and test.</p>{/if}
        </details>
      {/if}
    {/if}
  </section>
{:else if !plan && (bar.items.length || status)}
  <div class="downloads" class:tasks>
    {#if bar.items.length}
      <ThinBar label="All downloads" done={bar.done} total={bar.total} paused={queue.paused} />
      <div class="line">
        <span class="num"><span role="status">{progressLabel}</span>{#if bar.total} · {amount(bar.done)} of {amount(bar.total)}{/if}</span>
        {#if canPause || paused}
          <button class="btn sm ghost" disabled={queue.sending} onclick={() => queue.control(paused ? 'resume' : 'pause')}>{paused ? 'Resume' : 'Pause'}</button>
        {/if}
      </div>
      {#if bar.unknown}<p>Size still being checked.</p>{/if}
      <details class="more">
        <summary>Details</summary>
        {#each bar.items as row (row.id)}
          <p><strong>{row.name}</strong> · {row.message || row.state}</p>
        {/each}
        {#if bar.items.some(t => t.control)}
          {#if confirming}
            <p>Cancel these downloads? Installed tools stay. Unfinished model files may be removed.</p>
            <button class="btn sm" onclick={() => confirming = false}>Keep downloading</button>
            <button class="btn sm danger" onclick={() => { confirming = false; void queue.control('cancel'); }}>Cancel downloads</button>
          {:else}
            <button class="btn sm ghost" onclick={() => confirming = true}>Cancel downloads</button>
          {/if}
        {/if}
      </details>
    {/if}
    {#if status}
      <div class="line"><p role="alert">{status}</p>
        {#if !queue.active}<button class="btn sm" onclick={() => queue.retry()}>{queue.metered && !queue.offline ? 'Download now' : 'Try again'}</button>{/if}
      </div>
    {/if}
  </div>
{/if}

<style>
  .plan, .downloads { width: 100%; min-width: 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  .tasks { padding: var(--s-2) var(--s-6) var(--s-4); }
  .line { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; column-gap: var(--s-3); row-gap: var(--s-1); }
  .line p { flex: 1 1 170px; }
  .line .btn { flex: none; }
  .estimate { margin-block: var(--s-3) var(--s-2); }
  .group { padding-block: var(--s-4); border-bottom: 1px solid var(--c-line); }
  .group .line { color: var(--c-text); }
  .group .num { color: var(--c-muted); }
  .group details { margin-block: var(--s-3); }
  code { display: block; padding-block: var(--s-2); color: var(--c-text); font-size: var(--fs-sm); user-select: all; }
  .part { padding-block-start: var(--s-3); }
  .part .line { font-size: var(--fs-md); line-height: var(--lh-md); }
  strong, summary:hover { color: var(--c-text); font-weight: 550; }
  summary { cursor: pointer; }
  .more { max-height: min(22dvh, 145px); overflow: auto; }
  .more summary { min-height: var(--h-sm); align-content: center; }
  .downloads :global(.transfer) { margin-block: var(--s-1) var(--s-2); }
  p { margin: var(--s-1) 0 0; }
  .warn { color: var(--c-warning); }
</style>
