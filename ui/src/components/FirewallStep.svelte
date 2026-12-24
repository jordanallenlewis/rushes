<script lang="ts">
  // What this device's firewall needs from the person before others can use it: the same words on the Hardware page and
  // in the Add device dialog. The place around it says what that means there and holds the buttons.
  import type { SharingFirewall } from '../lib/types';
  import Icon from './Icon.svelte';

  let { firewall, asking = false }: { firewall: SharingFirewall; asking?: boolean } = $props();
</script>

<div class="step">
  <p class="why"><Icon name="warn" size={14} /><span>{firewall.text}</span></p>
  {#if firewall.steps.length > 1}<ol>{#each firewall.steps as step (step)}<li>{step}</li>{/each}</ol>
  {:else}{#each firewall.steps as step (step)}<p>{step}</p>{/each}{/if}
  {#if firewall.command}<pre class="mono">{firewall.command}</pre>{/if}
  {#if firewall.scope}<p>{firewall.scope}</p>{/if}
  {#if asking}<p class="now">{firewall.scope ? 'Waiting for your answer. Choose Yes in the question from Windows. If you do not see it, look in the taskbar.' : 'One moment…'}</p>{/if}
</div>

<style>
  .step { display: grid; gap: var(--s-4); max-width: 72ch; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  .why { display: flex; align-items: start; gap: var(--s-3); color: var(--c-warning); }
  .why :global(svg) { flex: none; margin-top: 1px; }
  ol { display: grid; gap: var(--s-2); margin: 0; padding-left: var(--s-6); }
  pre { margin: 0; padding: var(--s-4) var(--s-5); border-radius: var(--r-sm); background: var(--c-hover); color: var(--c-text); font-size: var(--fs-sm); white-space: pre-wrap; overflow-wrap: anywhere; user-select: all; }
  .now { color: var(--c-text); font-weight: 550; }
</style>
