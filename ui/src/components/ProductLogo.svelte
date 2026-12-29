<script lang="ts">
  import { products, type ProductId } from '../lib/logos';

  // The adjacent text supplies the accessible name. Unknown products keep their ordinary label.
  let { id, size = 20, inline = false }: { id?: string; size?: number; inline?: boolean } = $props();
  const logo = $derived(id && Object.hasOwn(products, id) ? products[id as ProductId] : null);
</script>

{#if logo}
  <img src={logo.file} alt="" data-product={id} class:inline draggable="false"
    width={id === 'graphics/bloodshot' ? Math.round(size * 2018 / 699) : size} height={size} />
{/if}

<style>
  img { flex: none; outline: none; object-fit: contain; vertical-align: middle; }
  .inline { margin-inline-end: var(--s-2); }
  [data-product='ollama'] { background: white; border-radius: var(--r-sm); padding: 1px; }
  [data-product='graphics/cinetic'], [data-product='graphics/bloodshot'] {
    background: light-dark(var(--c-text), transparent); border-radius: var(--r-xs);
  }
</style>
