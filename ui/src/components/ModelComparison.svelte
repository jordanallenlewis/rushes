<script lang="ts">
  import { amount, type ModelOption } from '../lib/localModels';

  let { options, job }: { options: ModelOption[]; job: string } = $props();

  // Fixed per workload, even when a different computer joins. Speed reaches half the scale
  // at the reference time and approaches zero for very long runs.
  const scales: Record<string, [number, number]> = {
    speech: [10, 3200e6], align: [10, 400e6], face: [10, 250e3], landmarks: [10, 4e6],
    matte: [600, 1100e6], thumbnail: [1, 1100e6], depth: [60, 120e6], audiotag: [10, 90e6],
  };
  const scale = $derived(scales[job] ?? [60, 1e9]);
</script>

{#snippet bar(fraction: number)}
  <span class="track" aria-hidden="true"><i style:width={`${Math.min(1, fraction) * 100}%`}></i></span>
{/snippet}

<p>Longer bars mean faster results, higher scores or more space used.</p>
<ul aria-label="Compare local models">
  {#each options as o (`${o.computer}/${o.model}`)}
    <li>
      <div><strong>{o.name}</strong>{o.where}</div>
      <div>
        Speed
        {#if o.speed === null}
          <span>Unknown</span>
        {:else}
          <span>{o.evidence} · {Number(o.speed.toPrecision(3))} s per {o.unit}</span>
          {@render bar(1 / (1 + o.speed / scale[0]))}
        {/if}
      </div>
      <div>
        Quality
        {#if o.quality === null}
          <span>Untested</span>
        {:else}
          <span>{o.quality} out of 100 · English</span>
          {@render bar(o.quality / 100)}
        {/if}
      </div>
      <div>
        Space on disk
        <span>{amount(o.size)} · {o.installed ? 'Installed' : `${amount(o.extra)} to download`}</span>
        {@render bar(o.size / scale[1])}
      </div>
      <div>
        Working memory
        <span>{amount(o.ram)}{o.graphics ? ` and ${amount(o.graphics)} of graphics memory` : ''}</span>
      </div>
      <div>{o.method}</div>
    </li>
  {/each}
</ul>
{#if job === 'speech' && options.some(o => o.quality !== null)}
  <p>The English score subtracts the percentage of word errors from 100 on one clip with many names.</p>
{/if}

<style>
  p, ul { margin: var(--s-4) 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  ul { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 152px), 1fr)); gap: var(--s-4) var(--s-6); list-style: none; padding: 0; }
  li { display: grid; grid-row: span 6; grid-template-rows: subgrid; min-width: 0; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; border-top: 1px solid var(--c-line); padding-top: var(--s-4); }
  div { display: flex; flex-direction: column; }
  strong, span { color: var(--c-text); }
  strong { font-weight: 600; font-size: var(--fs-md); line-height: var(--lh-md); }
  .track { display: block; margin-top: auto; padding-top: var(--s-2); background: linear-gradient(var(--c-line), var(--c-line)) bottom / 100% 4px no-repeat; }
  i { display: block; height: 4px; background: var(--c-text); border-radius: var(--r-xs); }
</style>
