<script lang="ts">
  import { untrack } from 'svelte';
  import { pluginNames } from '../lib/plugins';
  import { shell } from '../lib/shell.svelte';
  import { tools } from '../lib/tools.svelte';
  import ThinBar from './ThinBar.svelte';

  let { owner = true, forPlugin }: { owner?: boolean; forPlugin?: string } = $props();
  const paused = $derived(tools.held || tools.run?.state === 'paused');
  const label = $derived(tools.catalogue ? 'Updates' : tools.plugin ? pluginNames.get(tools.plugin.id) ?? 'Plugin' : 'First-choice tools');
  const progress = $derived(tools.catalogue ? tools.catalogue.action === 'undo' ? 'Restoring the previous version.' : 'Installing and testing updates.'
    : tools.plugin ? `Installing ${label}.` : 'Installing the selected tools.');
  $effect(() => {
    const runs = shell.runs;
    untrack(() => tools.rejoin(runs));
  });
</script>

{#if tools.installing || tools.held}
  <ThinBar {label} {paused} text={tools.held ? 'Paused. The current tool may start again when you resume.' : paused ? 'Installation paused.' : progress} />
  {#if owner && (tools.run || tools.held)}
    <button class="btn" disabled={tools.held && tools.installing} onclick={() => tools.control(paused ? 'resume' : 'pause')}>{paused ? 'Resume' : 'Pause'}</button>
    <button class="btn ghost" onclick={() => tools.control('cancel')}>Cancel</button>
  {/if}
{/if}
{#if !forPlugin || (tools.plugin?.id === forPlugin && tools.failed)}
  {#if owner && tools.failed && tools.plugin}
    <button class="btn" onclick={() => tools.retry()}>Try again</button>
  {/if}
  <p role="status">{tools.result}</p>
  {#if tools.log}
    <details open={tools.failed}>
      <summary>Details</summary>
      <pre>{tools.log}</pre>
    </details>
  {/if}
{/if}

<style>
  p, pre { color: var(--c-muted); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  p:not(:empty), button { margin-block: var(--s-2); }
  summary { cursor: pointer; }
  pre { white-space: pre-wrap; user-select: text; max-height: 9em; overflow: auto; }
</style>
