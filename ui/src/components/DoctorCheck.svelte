<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { doctorLine, doctorRows, type DoctorRow } from '../lib/doctor';
  import Icon from './Icon.svelte';

  // The first run's look at this computer (#44): `rushes doctor`, one row per thing it checks, and for each failure
  // the fix it gives. Before the check, while it runs and when it cannot run, the panel says so and offers the button.
  let phase = $state<'idle' | 'loading' | 'ready' | 'error'>('idle');
  let rows = $state<DoctorRow[]>([]);
  let notes = $state<string[]>([]);
  let problem = $state('');

  async function check() {
    phase = 'loading';
    try {
      const a = await app.client.doctor();
      rows = doctorRows(a);
      notes = a.warnings;
      phase = 'ready';
    } catch (e) {
      problem = e instanceof Error ? e.message : String(e);
      phase = 'error';
    }
  }
</script>

<section class="doctor" aria-label="This computer">
  {#if phase === 'idle'}
    <p class="quiet">Check that ffmpeg, an encoder and the models are ready before the first run.</p>
    <button class="btn" onclick={check}><Icon name="check" size={14} />Check this computer</button>
  {:else if phase === 'loading'}
    <p class="quiet" role="status" aria-busy="true">Checking ffmpeg, the encoders and the models…</p>
  {:else if phase === 'error'}
    <div role="alert"><p>The check did not run: {problem}</p><button class="btn" onclick={check}>Try again</button></div>
  {:else}
    <p class="line" role="status">{doctorLine(rows)}</p>
    <ul class="rows">
      {#each rows as row (row.id)}
        <li class:bad={!row.ok && row.needed} class:optional={!row.ok && !row.needed} data-testid="doctor-row">
          <span class="mark" aria-hidden="true"><Icon name={row.ok ? 'check' : 'warn'} size={14} /></span>
          <span class="what"><b>{row.title}</b><span class="sr">{row.ok ? ': ready' : row.needed ? ': needs a fix' : ': optional, not set up'}</span> <span class="detail">{row.detail}</span>
            {#if !row.ok}<span class="fix">{row.fix}</span>{/if}</span>
        </li>
      {/each}
    </ul>
    {#if notes.length}<details><summary>Notes from the check ({notes.length})</summary><ul class="notes">{#each notes as n, i (i)}<li>{n}</li>{/each}</ul></details>{/if}
    <button class="btn sm" onclick={check}>Check again</button>
  {/if}
</section>

<style>
  .doctor { display: flex; flex-direction: column; gap: var(--s-4); align-items: flex-start; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); }
  .line { font-weight: 600; }
  .rows { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s-2); width: 100%; }
  .rows li { display: grid; grid-template-columns: 18px minmax(0, 1fr); gap: var(--s-4); font-size: var(--fs-sm); }
  .mark { color: var(--c-success); padding-top: 2px; }
  .bad .mark { color: var(--c-danger); }
  .optional .mark { color: var(--c-faint); }
  .detail { color: var(--c-muted); }
  .fix { display: block; color: var(--c-text); }
  .notes { margin: var(--s-2) 0 0; padding-left: var(--s-6); color: var(--c-muted); font-size: var(--fs-sm); }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
