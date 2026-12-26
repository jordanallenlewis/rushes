<script lang="ts">
  // The mark beside the word for how a project stands (lib/standing.ts): no two states that ask for something different
  // share one, and none is told by its colour alone.
  import { MARKS, type StandingId } from '../lib/standing';
  import Icon from './Icon.svelte';
  let { standing }: { standing: StandingId } = $props();
  const mark = $derived(MARKS[standing]);
</script>

<span class="mark {mark}" data-mark={mark} aria-hidden="true">{#if mark === 'tick'}<Icon name="check" size={12} />{:else if mark === 'warn'}<Icon name="warn" size={12} />{:else if mark === 'pause'}<Icon name="pause" size={12} />{:else}<i></i>{/if}</span>

<style>
  .mark { flex: none; display: inline-grid; place-items: center; width: 12px; height: 12px; }
  i { box-sizing: border-box; width: 8px; height: 8px; border-radius: 50%; }
  .tick { color: var(--c-success); }
  .warn { color: var(--c-warning); }
  .grey i { width: 6px; height: 6px; background: var(--c-faint); }
  .ring i { border: 2px solid var(--c-text); }
  .live i { width: 6px; height: 6px; background: var(--c-text); animation: pulse 1.6s var(--ease) infinite; }
</style>
