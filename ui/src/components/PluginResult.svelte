<script lang="ts">
  import ProductLogo from './ProductLogo.svelte';
  import { pluginName, type PluginResult } from '../lib/storyboard';
  let { result }: { result: PluginResult } = $props();
</script>

<div>
  <p><span>Suggested</span> <strong><ProductLogo id={result.suggested} size={16} inline />{pluginName(result.suggested)}</strong></p>
  {#if result.reason}<p>{result.reason}</p>{/if}
  <p><span>Used</span> <strong><ProductLogo id={result.used} size={16} inline />{pluginName(result.used) || 'Could not tell'}</strong>{result.version ? ` ${result.version}` : ''}{result.licence ? ` · ${result.licence}` : ''}</p>
  {#if result.why}<p><strong>Why it changed</strong> {result.why}</p>{/if}
  {#if result.comparison}
    <p>In the finished video · {result.comparison}{result.similarity != null ? ` · ${Math.round(result.similarity * 100)}% similar` : ''}</p>
  {/if}
</div>

<style>
  div { display: grid; gap: var(--s-1); overflow-wrap: anywhere; }
  span { display: inline-block; min-width: 5.4em; }
  strong:has(:global(img)) { white-space: nowrap; }
  strong { color: var(--c-text); font-weight: var(--fw-lg); }
</style>
