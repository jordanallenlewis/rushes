<script lang="ts">
  import { commands } from '../lib/commands.svelte';
  import { shell } from '../lib/shell.svelte';
</script>

{#if commands.hints.length}
<footer class="statusbar">
  <div class="left">
    {#if shell.lastMessage}<span class="note" aria-hidden="true">{shell.lastMessage}</span>{/if}
  </div>
  <ul class="hints" aria-label="Shortcuts">
      {#each commands.hints as h (h.keys + h.title)}<li><kbd class="kbd">{h.keys}</kbd>{h.title}</li>{/each}
  </ul>
</footer>
{/if}

<style>
  .statusbar { flex: none; display: flex; align-items: center; gap: var(--s-6); height: var(--w-statusbar); padding: 0 var(--s-5); border-top: 1px solid var(--c-line); background: var(--c-surface); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .left { flex: 1; min-width: 0; display: flex; align-items: center; gap: var(--s-5); overflow: hidden; white-space: nowrap; }
  .note { overflow: hidden; color: var(--c-faint); text-overflow: ellipsis; }
  .hints { flex: none; display: flex; gap: var(--s-6); list-style: none; margin: 0; padding: 0; white-space: nowrap; }
  .hints li { display: inline-flex; align-items: center; gap: var(--s-3); }
  @media (max-width: 899px) { .statusbar { display: none; } }
  /* a tablet on its side is short of height, and has no keyboard for the hints: the toolbar carries the state there */
  @media (pointer: coarse) and (max-height: 900px) { .statusbar { display: none; } }
</style>
