<script lang="ts">
  import { untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { DoctorAnswer } from '../lib/doctor';
  import Icon from './Icon.svelte';

  let { auto = false, blocking = $bindable(null), line = $bindable(''), again = 'Check again' }: {
    auto?: boolean; blocking?: DoctorAnswer['error']; line?: string; again?: string;
  } = $props();
  let phase = $state<'idle' | 'loading' | 'ready' | 'error'>('idle');

  export async function check() {
    phase = 'loading';
    blocking = null;
    line = 'Checking…';
    try {
      const { ok, error } = await app.client.doctor();
      blocking = error;
      if (ok || error?.kind === 'missing_tool') {
        line = ok ? 'Check passed.' : 'Not ready.';
        phase = 'ready';
        return;
      }
    } catch {
      // No verdict from the server.
    }
    phase = 'error';
    line = 'Could not check this computer.';
  }
  $effect(() => { if (auto && untrack(() => phase) === 'idle') void check(); });
</script>

<section class="doctor" aria-label="This computer">
  {#if phase === 'idle'}
    <button class="btn" onclick={check}><Icon name="check" size={14} />Check this computer</button>
  {:else}
    <p role="status">{line}</p>
    {#if blocking}
      <p>{blocking.message}</p>
      <p>{blocking.fix}</p>
    {/if}
    {#if phase !== 'loading'}
      <button class="btn sm" onclick={check}>{phase === 'error' ? 'Try again' : again}</button>
    {/if}
  {/if}
</section>

<style>
  .doctor { display: flex; flex-direction: column; gap: var(--s-4); align-items: flex-start; overflow-wrap: anywhere; }
</style>
