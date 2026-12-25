<script lang="ts">
  import type { Snippet } from 'svelte';
  import Icon from './Icon.svelte';
  let { icon = 'film', title, level = 3, children }: { icon?: string; title: string; /** Of the heading: 2 right under the title of a page, 1 where it is the title. */ level?: 1 | 2 | 3; children?: Snippet } = $props();
</script>

<div class="empty enter">
  <span class="ic"><Icon name={icon} size={22} /></span>
  <svelte:element this={`h${level}`} class="title">{title}</svelte:element>
  {#if children}<div class="body">{@render children()}</div>{/if}
</div>

<style>
  .empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; text-align: center; padding: 32px; color: var(--c-muted); height: 100%; }
  .ic { width: 48px; height: 48px; border-radius: var(--r-lg); display: grid; place-items: center; background: var(--c-raised); border: 1px solid var(--c-line); color: var(--c-muted); }
  .title { color: var(--c-text); font-size: var(--fs-lg); }
  .body { max-width: 420px; }
  .body > :global(.btn) { margin-top: var(--s-6); }
</style>
