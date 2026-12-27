<script lang="ts">
  // A project's "More" menu on the project list (#256, #257): rename and delete, out of the way until asked for.
  import Icon from './Icon.svelte';

  // `down`: the menu opens below its button (a toolbar); otherwise above it (a card at the foot of the list).
  let { label, items, down = false }: { label: string; items: { label: string; icon: string; danger?: boolean; run: () => void }[]; down?: boolean } = $props();
  let open = $state(false);
  let room = $state(true); // above the button; in the first row there is none
  let root = $state<HTMLElement | null>(null);
  let button: HTMLButtonElement;

  function toggle() {
    open = !open;
    if (open && !down) {
      let top = 0;
      for (let el = button.parentElement; el; el = el.parentElement) if (/auto|scroll|hidden/.test(getComputedStyle(el).overflowY)) top = Math.max(top, el.getBoundingClientRect().top);
      room = button.getBoundingClientRect().top - top > items.length * (matchMedia?.('(pointer: coarse)').matches ? 44 : 32) + 16;
    }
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
    <div class="menu popover" class:down={down || !room} role="menu" tabindex="-1" onkeydown={key}>
      {#each items as item (item.label)}
        <button role="menuitem" class:danger={item.danger} onclick={() => { button.focus({ preventScroll: true }); close(false); item.run(); }}><Icon name={item.icon} size={14} />{item.label}</button>
      {/each}
    </div>
  {/if}
</div>

<style>
  .pm { position: relative; margin-left: auto; }
  .menu { position: absolute; z-index: 40; right: 0; bottom: calc(100% + var(--s-2)); width: 200px; padding: var(--s-2); }
  .menu.down { top: calc(100% + var(--s-2)); bottom: auto; }
  .menu button { display: flex; align-items: center; gap: var(--s-4); width: 100%; min-height: var(--h-sm); padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-text); text-align: left; }
  .menu button:hover, .menu button:focus-visible { background: var(--c-hover); }
  .menu button.danger { color: var(--c-danger); }
  @media (pointer: coarse) { .menu button { min-height: 44px; } }
</style>
