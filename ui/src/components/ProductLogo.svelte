<script lang="ts">
  import { products, type ProductId } from '../lib/logos';

  // Cards pass the label so a wordmark can stand in for it. Compact rows supply their own text.
  let { id, size = 20, inline = false, label }: {
    id?: string; size?: number; inline?: boolean; label?: string;
  } = $props();
  const logo = $derived(id && Object.hasOwn(products, id) ? products[id as ProductId] : null);
</script>

{#if logo && id === 'graphics/bloodshot'}
  {#if label}
    <img src={logo.file} alt={logo.name} data-product={id} draggable="false" width="87" height="30" />
  {/if}
{:else}
  {#if logo}
    <img src={logo.file} alt="" data-product={id} class:inline draggable="false" width={size} height={size} />
  {/if}{label ?? ''}
{/if}

<style>
  img { flex: none; outline: none; object-fit: contain; vertical-align: middle; }
  .inline { margin-inline-end: var(--s-2); }
  [data-product='ollama'] { background: white; border-radius: var(--r-sm); padding: 1px; }
  [data-product='graphics/cinetic'], [data-product='graphics/bloodshot'] {
    background: light-dark(var(--c-text), transparent); border-radius: var(--r-xs);
  }
</style>
