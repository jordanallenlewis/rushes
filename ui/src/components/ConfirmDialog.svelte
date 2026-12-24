<script lang="ts">
  import { onMount } from 'svelte';

  let { title, message, confirmLabel, cancelLabel = 'Keep running', destructive = false, option = '', onconfirm, oncancel }: {
    title: string; message: string; confirmLabel: string; cancelLabel?: string; destructive?: boolean;
    /** A choice that belongs to the question; it starts on, and `onconfirm` gets it. */
    option?: string;
    onconfirm: (option: boolean) => void; oncancel: () => void;
  } = $props();
  let chosen = $state(true);
  let dialog: HTMLDivElement;
  let cancel: HTMLButtonElement;

  // Focus returns to whatever opened the dialog (or the document's More button when that has gone).
  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    cancel.focus();
    return () => {
      const back = opener && opener.isConnected ? opener : document.querySelector<HTMLElement>('button[aria-haspopup="menu"]');
      requestAnimationFrame(() => back?.focus());
    };
  });
  function key(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); oncancel(); return; }
    if (e.key !== 'Tab') return;
    const items = [...dialog.querySelectorAll<HTMLElement>('button:not([disabled])')];
    const i = items.indexOf(document.activeElement as HTMLElement);
    const next = e.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : (i === items.length - 1 ? 0 : i + 1);
    items[next]?.focus();
    e.preventDefault();
  }
</script>

<div class="backdrop" role="presentation" onmousedown={(e) => e.currentTarget === e.target && oncancel()}>
  <div class="confirm panel" bind:this={dialog} role="alertdialog" tabindex="-1" aria-modal="true" aria-labelledby="confirm-title" aria-describedby="confirm-message" onkeydown={key}>
    <h2 id="confirm-title">{title}</h2>
    <p id="confirm-message">{message}</p>
    {#if option}<div class="option"><span id="confirm-option">{option}</span><button type="button" class="switch" role="switch" aria-checked={chosen} aria-labelledby="confirm-option" onclick={() => (chosen = !chosen)}></button></div>{/if}
    <div class="actions">
      <button class="btn" bind:this={cancel} onclick={oncancel}>{cancelLabel}</button>
      <button class="btn" class:danger={destructive} onclick={() => onconfirm(!!option && chosen)}>{confirmLabel}</button>
    </div>
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; z-index: 100; display: grid; place-items: center; padding: var(--s-6); background: color-mix(in srgb, var(--c-bg) 78%, transparent); }
  .option { display: flex; align-items: center; justify-content: space-between; gap: var(--s-6); margin-top: var(--s-5); min-height: var(--h-touch); }
  .option span { min-width: 0; overflow-wrap: anywhere; }
  .option .switch { flex: none; }
  .confirm { width: min(460px, 100%); padding: var(--s-8); box-shadow: var(--e-dialog); }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); }
  p { margin-top: var(--s-4); color: var(--c-muted); }
  .actions { display: flex; justify-content: flex-end; gap: var(--s-4); margin-top: var(--s-8); }
</style>
