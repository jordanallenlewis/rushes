<script lang="ts">
  // The app's own select: a filled 28 px control with its own chevron, never the browser's grey box. It is still a
  // native <select>, so the keyboard, screen readers and a phone's picker work as they always do.
  import type { Snippet } from 'svelte';
  import type { HTMLSelectAttributes } from 'svelte/elements';
  import Icon from './Icon.svelte';

  let { value = $bindable(), children, class: extra = '', ...rest }: HTMLSelectAttributes & { children: Snippet } = $props();
</script>

<span class="select {extra}">
  <select bind:value {...rest}>{@render children()}</select>
  <Icon name="chevron-down" size={14} />
</span>

<style>
  .select { position: relative; display: inline-flex; align-items: center; min-width: 0; }
  select {
    appearance: none; -webkit-appearance: none; min-width: 0; max-width: 100%; height: var(--h-sm); padding: 0 calc(var(--s-5) + 14px) 0 var(--s-4);
    border: 1px solid transparent; border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-text); font-size: var(--fs-sm); font-weight: 500;
    text-overflow: ellipsis; cursor: pointer; transition: background-color var(--m-fast) var(--ease), border-color var(--m-fast) var(--ease);
  }
  select:hover:not(:disabled) { background: var(--c-hover); }
  select:focus-visible { outline: 2px solid var(--c-focus); outline-offset: 1px; }
  select:disabled { color: var(--c-faint); cursor: default; }
  .select :global(svg) { position: absolute; right: var(--s-3); color: var(--c-muted); pointer-events: none; }
  .select :global(option) { background: var(--c-raised); color: var(--c-text); }
  @media (pointer: coarse) { select { height: var(--h-touch); } }
</style>
