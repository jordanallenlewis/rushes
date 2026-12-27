<script lang="ts">
  import type { ProjectKind } from '../lib/home';
  import Icon from './Icon.svelte';

  let { kind }: { kind: ProjectKind } = $props();
</script>

<span class="mark {kind}" aria-hidden="true">
  {#if kind === 'done'}<Icon name="check" />
  {:else if kind === 'stopped'}<Icon name="warn" />
  {:else}<i></i>{/if}
</span>

<style>
  .mark { flex: none; width: 16px; display: grid; place-items: center; }
  .done { color: var(--c-success); }
  .stopped { color: var(--c-warning); }
  i { width: 7px; height: 7px; border-radius: 50%; background: var(--c-faint); }
  .review i { width: 10px; height: 10px; background: transparent; border: 2px solid var(--c-warning); }
  .running i { background: var(--c-text); animation: pulse 1.6s var(--ease) infinite; }
</style>
