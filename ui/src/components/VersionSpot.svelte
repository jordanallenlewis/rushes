<script lang="ts">
  // The version that runs, at the foot of the sidebar and of the phone's navigation. It opens Settings, Updates, and
  // says calmly when an update waits. The words come from the engine, never from this page.
  import { updates } from '../lib/updates.svelte';
  let { rail = false, onopen }: { rail?: boolean; onopen?: () => void } = $props();
  const line = $derived(updates.line);
</script>

{#if line}
  <a class="version" class:rail class:news={!!line.news} href="#/settings/updates" aria-label={rail ? [line.label, line.news].filter(Boolean).join(', ') : undefined} title={rail ? [line.label, line.news].filter(Boolean).join(' · ') : 'Version and updates'} onclick={onopen} data-testid="version">
    <span class="num">{rail ? line.short : line.label}</span>{' '}{#if line.news}{#if rail}<i aria-hidden="true"></i>{:else}<span class="new">{line.news}</span>{/if}{/if}
  </a>
{:else}
  <!-- the version is on its way: its row is kept, so the rows over it do not move when it comes -->
  <span class="version" class:rail aria-hidden="true"></span>
{/if}

<style>
  .version { position: relative; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; column-gap: var(--s-4); min-height: var(--h-sm); padding: 0 var(--s-4); border-radius: var(--r-sm); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); text-decoration: none; }
  .version:focus-visible { outline-offset: -2px; }
  a.version:hover { background: var(--c-hover); color: var(--c-text); }
  .num { font-variant-numeric: tabular-nums; white-space: nowrap; }
  .new { color: var(--c-text); font-weight: 600; }
  .rail { justify-content: center; margin-inline: -4px; padding: 0; font-size: var(--fs-micro); }
  .rail .num { white-space: normal; overflow-wrap: anywhere; text-align: center; }
  i { position: absolute; top: -2px; right: 6px; width: 8px; height: 8px; border-radius: 50%; background: var(--c-text); }
  @media (pointer: coarse), (max-width: 37.5em) { .version { min-height: var(--h-touch); } }
</style>
