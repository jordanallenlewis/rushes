<script lang="ts">
  // A project's "More" menu on the project list (#256, #257): rename and delete, out of the way until asked for.
  import Icon from './Icon.svelte';
  import { closeOnLeave } from '../lib/focusTrap';

  // `down`: the menu opens below its button (a toolbar); otherwise above it (a card at the foot of the list).
  let { label, items, down = false }: { label: string; items: { label: string; icon: string; danger?: boolean; run: () => void }[]; down?: boolean } = $props();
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
    else if (e.key === 'Home' || e.key === 'End') { e.preventDefault(); all.at(e.key === 'Home' ? 0 : -1)?.focus(); }
  }
  function outside(e: PointerEvent) {
    if (open && root && !root.contains(e.target as Node)) close(false);
  }
</script>

<svelte:window onpointerdown={outside} />

<div class="pm" bind:this={root} use:closeOnLeave={() => close(false)}>
  <button class="btn icon ghost" bind:this={button} aria-label={label} aria-haspopup="menu" aria-expanded={open} onclick={toggle}><Icon name="more" /></button>
  {#if open}
    <div class="menu popover" class:down role="menu" aria-label={label} tabindex="-1" onkeydown={key}>
      {#each items as item (item.label)}
        <button role="menuitem" class:danger={item.danger} onclick={() => { button.focus(); close(false); item.run(); }}><Icon name={item.icon} size={14} />{item.label}</button>
      {/each}
    </div>
  {/if}
</div>

<style>
  .pm { position: relative; margin-left: auto; }
  .menu { position: absolute; z-index: 40; right: 0; bottom: calc(100% + var(--s-2)); width: 12.5rem; max-width: calc(100vw - 2 * var(--s-4)); padding: var(--s-2); }
  .menu.down { top: calc(100% + var(--s-2)); bottom: auto; }
  .menu button { display: flex; align-items: center; gap: var(--s-4); width: 100%; min-height: var(--h-sm); padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-text); text-align: left; }
  .menu button:hover, .menu button:focus-visible { background: var(--c-hover); }
  .menu button.danger { color: var(--c-danger); }
  @media (pointer: coarse) { .menu button { min-height: 44px; } }
  :global(html[data-text='large']) .menu button { height: auto; }
</style>
