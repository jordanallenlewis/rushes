<script lang="ts">
  // The status bar, 28 px: on the left what the open project is doing and the last message, on the right up to three
  // shortcuts of the open screen. Nothing here is the only way to do something.
  //
  // Invariants
  // - Nothing moves when it gets something to say. A project's pages always keep its room; any other page has the bar only
  //   for shortcuts, and a message there never draws it: the message is in the bell. Test: status-bar.test.ts and
  //   notices-place.spec.ts "the bar at the foot".
  import { app } from '../lib/app.svelte';
  import { commands } from '../lib/commands.svelte';
  import { notices } from '../lib/notices.svelte';
  import { shell } from '../lib/shell.svelte';
  import Icon from './Icon.svelte';

  /** How long a message stays readable here. */
  const STAY_MS = 20_000;
  const st = $derived(shell.status);
  const project = $derived(!!app.route.take && ['storyboard', 'run', 'review', 'outputs'].includes(app.route.view));
  const hints = $derived(commands.hints);
  const message = $derived(shell.lastMessage);
  $effect(() => {
    if (!message) return;
    const over = setTimeout(() => { notices.last = null; shell.lastMessage = null; }, STAY_MS);
    return () => clearTimeout(over);
  });
</script>

{#if project || st || hints.length}
<footer class="statusbar">
  <div class="left">
    {#if st}
      <span class="state {st.tone ?? 'neutral'}" role={st.quiet ? undefined : 'status'}>{#if st.icon}<Icon name={st.icon} size={12} />{/if}{st.text}{#if st.detail}<span class="detail">{' · '}{st.detail}</span>{/if}</span>
      {#if st.note}<span class="note">{st.note}</span>{/if}
    {/if}
    {#if message}<span class="note said" aria-hidden="true">{message}</span>{/if}
  </div>
  {#if hints.length}
    <ul class="hints" aria-label="Shortcuts">
      {#each hints as h (h.keys + h.title)}<li><kbd class="kbd">{h.keys}</kbd>{h.title}</li>{/each}
    </ul>
  {/if}
</footer>
{/if}

<style>
  .statusbar { flex: none; display: flex; align-items: center; gap: var(--s-6); height: var(--w-statusbar); padding: 0 var(--s-5); border-top: 1px solid var(--c-line); background: var(--c-surface); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .left { flex: 1; min-width: 0; display: flex; align-items: center; gap: var(--s-5); overflow: hidden; white-space: nowrap; }
  .state { flex: none; display: inline-flex; align-items: center; gap: var(--s-2); color: var(--c-muted); font-weight: 600; }
  .state.running { color: var(--c-text); }
  .state.success { color: var(--c-success); }
  .state.warning { color: var(--c-warning); }
  .state.danger { color: var(--c-danger); }
  .detail { font-weight: 400; }
  .note { overflow: hidden; color: var(--c-faint); text-overflow: ellipsis; }
  .said { min-width: 0; color: var(--c-muted); }
  .hints { flex: none; display: flex; gap: var(--s-6); list-style: none; margin: 0; padding: 0; white-space: nowrap; }
  .hints li { display: inline-flex; align-items: center; gap: var(--s-3); }
  @media (max-width: 899px) { .hints { display: none; } }
  @media (max-width: 600px) { .statusbar { display: none; } }
  /* a tablet on its side is short of height, and has no keyboard for the hints: the toolbar carries the state there */
  @media (pointer: coarse) and (max-height: 900px) { .statusbar { display: none; } }
</style>
