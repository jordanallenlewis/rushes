<script lang="ts">
  // Rename a project (#256). A manual name wins over the video's title; "Use the video's title" drops it again.
  import { onMount } from 'svelte';

  let { current, title = null, manual = false, onsave, oncancel }: {
    current: string; title?: string | null; manual?: boolean;
    onsave: (name: string | null) => void; oncancel: () => void;
  } = $props();
  // svelte-ignore state_referenced_locally
  let value = $state(current);
  let input: HTMLInputElement;
  const MAX = 120;
  const clean = $derived(value.split(/\s+/).filter(Boolean).join(' '));
  const problem = $derived(!clean ? 'Give the project a name.' : clean.length > MAX ? `Use at most ${MAX} characters.` : '');

  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    input.focus();
    input.select();
    return () => requestAnimationFrame(() => opener?.isConnected && opener.focus());
  });
  function submit(e: SubmitEvent) {
    e.preventDefault();
    if (!problem) onsave(clean);
  }
  function key(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); oncancel(); }
  }
</script>

<div class="backdrop" role="presentation" onmousedown={(e) => e.currentTarget === e.target && oncancel()}>
  <div class="confirm panel" role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="rename-title" onkeydown={key}>
  <form onsubmit={submit}>
    <h2 id="rename-title">Rename project</h2>
    <label class="field">
      <span class="label">Name</span>
      <input bind:this={input} bind:value maxlength={MAX + 20} aria-invalid={!!problem} aria-describedby="rename-help" />
    </label>
    <p id="rename-help" class:error={!!problem}>{problem || 'Your name stays, even when a later run picks a new video title.'}</p>
    <div class="actions">
      {#if manual && title}<button type="button" class="btn ghost reset" onclick={() => onsave(null)}>Use the video's title</button>{/if}
      <button type="button" class="btn" onclick={oncancel}>Cancel</button>
      <button type="submit" class="btn primary" disabled={!!problem}>Save</button>
    </div>
  </form>
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; z-index: 100; display: grid; place-items: center; padding: var(--s-6); background: color-mix(in srgb, var(--c-bg) 78%, transparent); }
  .confirm { width: min(500px, 100%); padding: var(--s-8); box-shadow: var(--e-dialog); }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); }
  .field { display: grid; gap: var(--s-2); margin-top: var(--s-6); }
  input { min-height: 40px; padding: 0 var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-bg); color: var(--c-text); font: inherit; }
  input:focus-visible { outline: 2px solid var(--c-accent); outline-offset: 1px; }
  p { margin-top: var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); }
  p.error { color: var(--c-danger); }
  .actions { display: flex; justify-content: flex-end; gap: var(--s-4); margin-top: var(--s-8); }
  .reset { margin-right: auto; }
</style>
