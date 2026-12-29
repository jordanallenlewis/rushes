<script lang="ts">
  // The anonymous usage reports: what is sent, the exact text, the switch and the random id. One block in the settings,
  // where the switch acts at once, and one step of the first setup (`setup`), where Continue saves it.
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { reportsLine, reportsOn } from '../lib/reports';
  import type { TelemetryReport, TelemetryStatus } from '../lib/types';

  let { setup = false, review = false, on = $bindable(true) }: { setup?: boolean; review?: boolean; on?: boolean } = $props();
  let now = $state<TelemetryStatus | null>(null);
  let report = $state<TelemetryReport | null>(null);
  let busy = $state(false);
  let previewed = $state(false);
  const line = $derived(review && now && !now.collecting ? 'Rushes collects no reports. You can preview an example below.' : now && !setup ? reportsLine(now) : '');

  onMount(() => {
    app.client.telemetry().then((s) => { now = s; if (!setup) on = review ? s.sending : reportsOn(s); }).catch((e) => app.error(e, 'Could not read the choice about usage reports'));
  });
  async function change(body: { enabled?: boolean; seen?: boolean; reset?: boolean }, failed: string) {
    if (busy) return;
    busy = true;
    try {
      now = await app.client.setTelemetry(body);
      on = review ? now.sending : reportsOn(now);
      if (report) report = await app.client.telemetryReport(); // what is shown stays what would be sent
      if (body.reset) app.toast('ok', 'The random id was replaced.');
    } catch (e) { app.error(e, failed); } finally { busy = false; }
  }
  function toggle() {
    if (setup) on = !on;
    else void change(on ? { enabled: false } : { enabled: true, seen: true }, 'Could not save the choice');
  }
  async function show() {
    if (report) { report = null; return; }
    if (busy) return;
    busy = true;
    try { report = await app.client.telemetryReport(); previewed = true; } catch (e) { app.error(e, 'Could not make the report'); } finally { busy = false; }
  }
  const KIND = { waiting: 'Waiting to be sent, exactly like this:', last: 'The last report, exactly like this:', example: 'An example from this computer, exactly as it would be sent:' } as const;
</script>

<!-- the line keeps its place while the answer is on its way: the rows under it do not move -->
{#if line || (!setup && !now)}<p class="line">{line}</p>{/if}
<div class="rows">
  {#if review && now?.collecting && !previewed && !on}<p class="dim">Read the example before turning on reports.</p>{/if}
  <div class="row">
    <div class="what">
      <span id="ur-send">Send anonymous usage reports</span>
      <small id="ur-what">{#if setup && review}Share how long each step takes and which errors occur.{:else}After each run: the Rushes version, the kind of system, processor and graphics chip, the time per step and the kind of error. Never footage, words, names, folders, addresses or keys. Deleted after 90 days, and from backups up to 30 days later.{/if}</small>
    </div>
    <button class="switch" role="switch" aria-labelledby="ur-send" aria-describedby="ur-what" aria-checked={on} disabled={review ? !now?.collecting || (!on && !previewed) : !setup && !now} aria-disabled={busy} onclick={toggle}></button>
  </div>
  <div class="row">
    <div class="what"><span>What is in a report</span><small>The whole text, nothing left out.</small></div>
    <button class="btn" aria-expanded={!!report} aria-controls="ur-text" aria-disabled={busy} onclick={show}>{report ? 'Hide it' : 'Show exactly what'}</button>
  </div>
  <div id="ur-text" class="text" role="status" hidden={!report}>
    {#if report}
      {#if setup && review}<p class="dim">Each report includes your system and hardware, the Rushes version, timings and errors. Your footage and words stay out. Reports are deleted after 90 days and from backups within another 30 days.</p>{/if}
      <p class="dim">{KIND[report.kind]}</p>
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <pre class="mono" tabindex="0" aria-label="The text of the report">{report.reports.join('')}</pre>
    {/if}
  </div>
  {#if !setup || (review && now?.id)}
    <div class="row">
      <div class="what"><span>Random id</span><small>{now?.id ? 'Not made from anything on this computer. A new one cannot be linked to the old one.' : 'None now. One is made when reports start.'}</small></div>
      <button class="btn" disabled={!now?.id} aria-disabled={busy} onclick={() => change({ reset: true }, 'Could not replace the id')}>Reset id</button>
    </div>
  {/if}
</div>

<style>
  /* the settings' rows, with room for a longer line under the first label */
  .row { display: flex; align-items: center; justify-content: space-between; gap: var(--s-6); min-height: var(--h-touch); padding: var(--s-3) 0; }
  .row:not(:first-child) { border-top: 1px solid var(--c-line); }
  .row > button { flex: none; }
  .what { display: flex; flex-direction: column; min-width: 0; }
  .what small { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  /* room for two lines, which it takes where the letters are wider or the column is narrow: its length never moves the rows */
  .line { min-height: 2lh; margin-bottom: var(--s-3); color: var(--c-muted); }
  .dim { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .text { padding: var(--s-2) 0 var(--s-5); }
  .text[hidden] { display: none; }
  pre { max-height: 240px; margin: var(--s-3) 0 0; padding: var(--s-4) var(--s-5); overflow: auto; border-radius: var(--r-sm); background: var(--c-surface); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; white-space: pre-wrap; }
</style>
