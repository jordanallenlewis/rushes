<script lang="ts">
  // Every shortcut that works on this screen, read from the command registry (nothing is listed by hand).
  import { commands, showKeys } from '../lib/commands.svelte';
  import { popIn, popOut } from '../lib/motion';
  let { onclose }: { onclose: () => void } = $props();
  const groups = $derived.by(() => {
    const m = new Map<string, { id: string; keys: string; what: string }[]>();
    // the open view's groups first, each in the order its commands were registered
    for (const c of [...commands.available].reverse()) if (c.keys) m.set(c.group, [{ id: c.id, keys: c.keys, what: c.title }, ...(m.get(c.group) ?? [])]);
    return [...m.entries()].reverse();
  });
  let sheet = $state<HTMLDivElement>();
  const opener = document.activeElement;
  $effect(() => {
    sheet?.focus();
    return () => {
      const target = opener instanceof HTMLElement && opener.isConnected && opener !== document.body ? opener : document.querySelector<HTMLElement>('.dec.current button') ?? document.querySelector<HTMLElement>('.view');
      target?.focus({ preventScroll: true });
    };
  });
</script>

<div class="smoke scrim" role="presentation" onclick={onclose}></div>
<div class="sheet dialog" bind:this={sheet} tabindex="-1" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts" in:popIn out:popOut>
  <header>
    <h2>Keyboard shortcuts</h2>
    <button class="btn ghost icon" aria-label="Close" onclick={onclose}>&#x2715;</button>
  </header>
  <div class="cols">
    {#each groups as [group, list] (group)}
      <section>
        <h3 class="label">{group}</h3>
        {#each list as s (s.id)}
          <div class="row" data-command={s.id}>
            <span>{s.what}</span>
            <span class="keys">{#each showKeys(s.keys) as k, i (k)}{#if i}<span class="or">or</span>{/if}<kbd class="kbd">{k}</kbd>{/each}</span>
          </div>
        {/each}
      </section>
    {/each}
  </div>
</div>

<style>
  .scrim { z-index: 50; }
  .sheet { position: fixed; z-index: 51; left: 50%; top: 50%; translate: -50% -50%; width: min(860px, 92vw); max-height: 80vh; overflow: auto; padding: var(--s-7) var(--s-8); animation: none; outline: none; }
  header { display: flex; align-items: center; justify-content: space-between; margin-bottom: var(--s-5); }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: var(--fw-xl); }
  /* newspaper columns: a short group sits under a long one instead of leaving a hole beside it */
  .cols { columns: 2 360px; column-gap: var(--s-9); }
  section { break-inside: avoid; margin-bottom: var(--s-7); }
  h3 { margin-bottom: var(--s-3); }
  .row { display: flex; justify-content: space-between; align-items: center; gap: var(--s-5); min-height: var(--h-sm); border-bottom: 1px solid var(--c-line); color: var(--c-muted); }
  .keys { display: inline-flex; gap: var(--s-2); align-items: center; }
  .or { color: var(--c-faint); font-size: var(--fs-sm); }
</style>
