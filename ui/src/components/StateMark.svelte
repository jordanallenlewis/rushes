<script lang="ts">
  // The state of a project as a shape, the same on Home, in the sidebar and in the toolbar. No two states share one:
  // a tick is done, a ring waits for you, a triangle stopped, a beating dot runs, a grey dot has not started.
  // The word is always beside it or in the accessible name.
  import Icon from './Icon.svelte';
  import type { MarkKind } from '../lib/home';

  let { kind }: { kind: MarkKind } = $props();
</script>

<span class="mark {kind}" data-mark-kind={kind} aria-hidden="true">
  {#if kind === 'done'}<Icon name="check" size={14} />{:else if kind === 'stopped'}<Icon name="warn" size={14} />{:else}<i></i>{/if}
</span>

<style>
  .mark { flex: none; display: inline-grid; place-items: center; width: 16px; height: 16px; color: var(--c-text); }
  i { box-sizing: border-box; width: 8px; height: 8px; border-radius: 50%; background: var(--c-faint); }
  .review i { width: 10px; height: 10px; border: 2px solid var(--c-text); background: transparent; }
  .running i { background: var(--c-text); animation: pulse 1.6s var(--ease) infinite; }
</style>
