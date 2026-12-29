<script lang="ts">
  import { untrack } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { downloads as queue, modelSource } from '../../lib/setupDownloads.svelte';
  import { products } from '../../lib/logos';
  import { amount } from '../../lib/localModels';
  import { managed } from '../../lib/managed.svelte';
  import { shell } from '../../lib/shell.svelte';
  import { tools } from '../../lib/tools.svelte';
  import ThinBar from '../ThinBar.svelte';
  import Icon from '../Icon.svelte';
  import ProductLogo from '../ProductLogo.svelte';

  let { summary = false, speech = false, tasks = false }: { summary?: boolean; speech?: boolean; tasks?: boolean } = $props();
  let confirming = $state(false);
  const plan = $derived(summary || speech);
  const bar = $derived(queue.bar);
  const paused = $derived(bar.items.some(t => t.resume));
  const waiting = $derived(bar.items.some(t => t.state === 'waiting'));
  const canPause = $derived(bar.items.some(t => t.pause));
  const checking = $derived(bar.items.length > 0 && bar.items.every(t => ['testing', 'passed', 'failed', 'checking'].includes(t.state) || (t.size > 0 && t.done >= t.size)));
  const progressLabel = $derived(paused ? 'Paused' : waiting ? 'Waiting for approval' : queue.paused ? 'Waiting' : checking ? 'Checking'
    : bar.items.every(t => t.state === 'installing') ? 'Installing tools' : 'Downloading');
  const status = $derived(queue.problem || queue.failures[0]?.message);
  const packages = $derived(queue.advice?.packages);
  const source = $derived(queue.rows.missing.length && packages?.source && packages.command);
  const unknown = $derived(queue.desktop?.part === 'ffmpeg' && queue.desktop.state === 'downloading' && !queue.desktop.total);
  $effect(() => {
    if (!plan) return queue.observe();
  });
  $effect(() => {
    if (plan) return;
    const runs = shell.runs;
    untrack(() => tools.rejoin(runs));
  });
</script>

{#snippet devices()}
  {#each queue.rows.groups as d (d.id)}
    {#if !d.online}
      <p>{d.name} is offline. Its readings are out of date.</p>
    {:else}
      <div class="group">
        <div class="line"><strong>{d.id === 'local' ? 'This computer' : d.name}</strong><span class="num">{amount(d.disk)} needed</span></div>
        {#if d.id === 'local'}
          {#each queue.rows.runtimes as r (r.id)}
            <div class="part">
              <div class="line"><span>{r.name}</span><span class="num">About {amount(r.size)}</span></div>
              <p>{r.id} · {r.licence} · PyPI</p>
            </div>
          {/each}
        {/if}
        {#each d.rows as { job, title, option: o } (job)}
          {@const publisher = modelSource(o)}
          <div class="part">
            <div class="line"><span>{title}</span><span class="num">{o.installed ? 'Installed' : amount(o.extra)}</span></div>
            <p>{o.name} · {o.licence} ·
              {#if publisher === products.huggingface.name}<span class="publisher"><ProductLogo id="huggingface" size={16} inline />{publisher}</span>
              {:else}{publisher}{/if}
            </p>
            <p>{o.reason}</p>
          </div>
        {/each}
        {#if d.short}<p class="warn">Free another {amount(d.short)} on {d.name} or choose fewer tools.</p>{/if}
      </div>
    {/if}
  {/each}
  {#if source}
    <p>Rushes cannot install tools in this copy. In the Rushes source folder, run the following command and restart Rushes.</p>
    <code>{source}</code>
  {/if}
  {#if queue.rows.blocked.length}
    {#each queue.rows.unavailable as why}<p>{why}</p>{/each}
    <p>Unavailable for now · {queue.rows.blocked.map(item => item.title).join(', ')}</p>
    <button class="btn sm" onclick={() => queue.refresh()}>Check again</button>
  {/if}
  {#if queue.desktop?.part === 'ffmpeg'}
    <p>FFmpeg · GPL · {queue.desktop.message}</p>
  {:else if managed.parts?.ffmpeg}
    <p>Choose Computers to install FFmpeg for video playback and export.</p>
  {/if}
  {#if queue.bytes}<p>Estimated at 10 MB per second, plus about 35 seconds to install and test.</p>{/if}
{/snippet}

{#snippet install()}
  {#if queue.canInstall}
    <button class="btn install" disabled={queue.active || queue.checking || queue.offline} onclick={() => queue.installMissing()}>
      <Icon name="download" size={17} />{queue.installing ? 'Installing tools…' : 'Install missing tools'}
    </button>
  {/if}
{/snippet}

{#if plan && app.caps.local_models}
  {#if speech}
    <section class="plan" aria-label="Download estimate">
      {#if queue.checking}
        <p role="status">Checking what fits on this computer…</p>
      {:else if queue.advice}
        <div class="line estimate">
          <strong>{queue.bytes ? queue.size + ' to download' : unknown ? 'Checking the download size…'
            : queue.rows.blocked.length ? 'You can use the example transcript.' : 'No download needed'}</strong>
          {#if queue.offline && queue.bytes}
            <span>You can try the example offline.</span>
          {:else if queue.metered && queue.bytes}
            <span>Waiting for an unmetered connection.</span>
          {:else if !unknown && queue.bytes}
            <span>{queue.estimate} including the test</span>
          {/if}
        </div>
        <div class="line actions">
          {@render install()}
          <details>
            <summary>Details</summary>
            {@render devices()}
          </details>
        </div>
      {/if}
    </section>
  {:else if source}
    <details>
      <summary>Details</summary>
      {@render devices()}
    </details>
  {:else}
    {@render install()}
  {/if}
{:else if !plan && (bar.items.length || status)}
  <div class="downloads" class:tasks>
    {#if bar.items.length}
      <ThinBar label="All downloads" done={bar.done} total={bar.unknown ? 0 : bar.total} paused={queue.paused} />
      <div class="line">
        <span class="num"><span role="status">{progressLabel}</span>{#if bar.total} · {amount(bar.done)} of {amount(bar.total)}{/if}</span>
        {#if canPause || paused}
          <button class="btn sm ghost" disabled={queue.sending} onclick={() => queue.control(paused ? 'resume' : 'pause')}>{paused ? 'Resume' : 'Pause'}</button>
        {/if}
      </div>
      <details class="more">
        <summary>Details</summary>
        {#each bar.items as row (row.id)}
          <p><strong>{#if row.product}<ProductLogo id={row.product} size={16} inline />{/if}{row.name}</strong> · {row.message || row.state}</p>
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
  .plan, .downloads { width: 100%; min-width: 0; color: var(--c-muted); text-align: start; font-size: var(--fs-md); line-height: 1.45; overflow-wrap: anywhere; }
  .tasks { padding: var(--s-2) var(--s-6) var(--s-4); }
  .downloads, details, code { font-size: var(--fs-sm); line-height: 1.5; }
  .line { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; column-gap: var(--s-3); row-gap: var(--s-1); }
  .line p { flex: 1 1 170px; }
  .line .btn { flex: none; }
  .install { min-height: var(--h-touch); font-size: var(--fs-sm); margin-top: var(--s-4); }
  .actions .install { margin-top: 0; }
  .plan { margin-top: var(--s-7); border-top: 1px solid var(--c-line); padding-top: var(--s-6); }
  .estimate { margin-bottom: var(--s-4); }
  .actions { gap: var(--s-3); }
  .actions details[open] { width: 100%; }
  .group { padding-block: var(--s-4); border-bottom: 1px solid var(--c-line); }
  .group .line { color: var(--c-text); }
  .group .num { color: var(--c-muted); }
  code { display: block; padding-block: var(--s-2); color: var(--c-text); user-select: all; }
  .part { padding-block-start: var(--s-3); }
  .publisher { white-space: nowrap; }
  .part .line { font-size: var(--fs-md); }
  strong, summary:hover { color: var(--c-text); font-weight: 550; }
  summary { cursor: pointer; min-height: var(--h-md); align-content: center; text-align: start; }
  .more { max-height: min(22dvh, 145px); overflow: auto; }
  .more summary { min-height: var(--h-sm); }
  .downloads :global(.transfer) { margin-block: var(--s-1) var(--s-2); }
  p { margin: var(--s-1) 0 0; }
  .warn { color: var(--c-warning); }
  @media (max-width: 600px) {
    .downloads:has(.more:not([open])) { display: grid; grid-template-columns: 1fr auto; align-items: center; gap: 0 var(--s-4); }
    .downloads > :global(:not(.line, .more)), .downloads .line:has([role="alert"]) { grid-column: 1 / -1; }
    .plan { margin-top: var(--s-5); padding-top: var(--s-5); }
    .estimate span { font-size: var(--fs-sm); }
  }
</style>
