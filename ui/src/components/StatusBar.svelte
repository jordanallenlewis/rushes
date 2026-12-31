<script lang="ts">
  // The status bar, 28 px: on the left what the open project is doing (or the last message), on the right up to three
  // shortcuts of the open screen. Nothing here is the only way to do something.
  import { commands } from '../lib/commands.svelte';
  import { shell } from '../lib/shell.svelte';
  import Icon from './Icon.svelte';

  const st = $derived(shell.status);
  // a page with nothing to say gets the room instead of an empty strip
  const says = $derived(!!st || !!shell.lastMessage || commands.hints.length > 0);
</script>

{#if says}
<footer class="statusbar">
  <div class="left">
    {#if st}
      <span class="state {st.tone ?? 'neutral'}" role="status">{#if st.icon}<Icon name={st.icon} size={12} />{/if}{st.text}{#if st.detail}<span class="detail">{' · '}{st.detail}</span>{/if}</span>
      {#if st.note}<span class="note">{st.note}</span>{/if}
    {:else if shell.lastMessage}
      <span class="note" aria-hidden="true">{shell.lastMessage}</span>
    {/if}
  </div>
  {#if commands.hints.length}
    <ul class="hints" aria-label="Shortcuts">
      {#each commands.hints as h (h.keys + h.title)}<li><kbd class="kbd">{h.keys}</kbd>{h.title}</li>{/each}
    </ul>
  {/if}
</footer>
{/if}

<style>
  .statusbar { flex: none; display: flex; align-items: center; gap: var(--s-6); height: var(--w-statusbar); padding: 0 var(--s-5); border-top: 1px solid var(--c-line); background: var(--c-surface); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .left { flex: 1; min-width: 0; display: flex; align-items: center; gap: var(--s-5); overflow: hidden; white-space: nowrap; }
  .state { display: inline-flex; align-items: center; gap: var(--s-2); color: var(--c-muted); font-weight: 600; }
  .state.running { color: var(--c-text); }
  .state.success { color: var(--c-success); }
  .state.warning { color: var(--c-warning); }
  .state.danger { color: var(--c-danger); }
  .detail { font-weight: 400; }
  .note { overflow: hidden; color: var(--c-faint); text-overflow: ellipsis; }
  .hints { flex: none; display: flex; gap: var(--s-6); list-style: none; margin: 0; padding: 0; white-space: nowrap; }
  .hints li { display: inline-flex; align-items: center; gap: var(--s-3); }
  @media (max-width: 899px) { .hints { display: none; } }
  @media (max-width: 600px) { .statusbar { display: none; } }
  /* a tablet on its side is short of height, and has no keyboard for the hints: the toolbar carries the state there */
  @media (pointer: coarse) and (max-height: 900px) { .statusbar { display: none; } }
</style>
