<script lang="ts">
  // A project's "More" menu on the project list (#256, #257): rename and delete, out of the way until asked for.
  import Icon from './Icon.svelte';

  let { label, items }: { label: string; items: { label: string; icon: string; danger?: boolean; run: () => void }[] } = $props();
  let open = $state(false);
  let root = $state<HTMLElement | null>(null);
  let button: HTMLButtonElement;

  function toggle() {
    open = !open;
    if (open) requestAnimationFrame(() => root?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus());
  }
  function close(focus = true) {
    open = false;
    if (focus) requestAnimationFrame(() => button?.focus());
  }
  function key(e: KeyboardEvent) {
    const all = [...(root?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])];
    const at = all.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); all[(at + (e.key === 'ArrowDown' ? 1 : -1) + all.length) % all.length]?.focus(); }
  }
  function outside(e: PointerEvent) {
    if (open && root && !root.contains(e.target as Node)) close(false);
  }
</script>

<svelte:window onpointerdown={outside} />

<div class="pm" bind:this={root}>
  <button class="btn icon ghost" bind:this={button} aria-label={label} aria-haspopup="menu" aria-expanded={open} onclick={toggle}><Icon name="more" /></button>
  {#if open}
    <div class="menu panel" role="menu" tabindex="-1" onkeydown={key}>
      {#each items as item (item.label)}
        <button role="menuitem" class:danger={item.danger} onclick={() => { close(false); item.run(); }}><Icon name={item.icon} size={14} />{item.label}</button>
      {/each}
    </div>
  {/if}
</div>

<style>
  .pm { position: relative; margin-left: auto; }
  .menu { position: absolute; z-index: 40; right: 0; bottom: calc(100% + var(--s-4)); width: 200px; padding: var(--s-4); box-shadow: var(--e-2); }
  .menu button { display: flex; align-items: center; gap: var(--s-8); width: 100%; min-height: 40px; padding: 0 var(--s-8); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-text); text-align: left; cursor: pointer; }
  .menu button:hover, .menu button:focus-visible { background: var(--c-hover); }
  .menu button.danger { color: var(--c-danger); }
  @media (pointer: coarse) { .menu button { min-height: 44px; } }
</style>
