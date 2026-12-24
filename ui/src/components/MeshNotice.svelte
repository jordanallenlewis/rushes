<script lang="ts">
  // Under the toolbar of a project that another device holds, when it cannot be changed now: why, before anyone tries.
  import { app } from '../lib/app.svelte';
  import { ago } from '../lib/runs';
  import type { Stop } from '../lib/mesh.svelte';
  import Icon from './Icon.svelte';

  let { stop }: { stop: Stop } = $props();
  const away = $derived(app.on?.state === 'offline' && app.on.seen ? ` It was last seen ${ago(app.on.seen)}.` : '');
</script>

<div class="notice" role="status" data-testid="mesh-notice"><Icon name={stop.look ? 'eye' : 'warn'} size={14} /><p><b>{stop.short}.</b> {stop.text}{away}</p></div>

<style>
  .notice { display: flex; align-items: flex-start; gap: var(--s-4); margin: 0; padding: var(--s-4) var(--s-8); border-bottom: 1px solid var(--c-line); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .notice > :global(svg) { flex: none; margin-top: 2px; }
  p { margin: 0; min-width: 0; overflow-wrap: anywhere; }
  b { color: var(--c-text); font-weight: 600; }
  @media (max-width: 600px) { .notice { padding-inline: var(--s-6); } }
</style>
