<script lang="ts">
  // Before / after's "Stage to compare" (#455): a stage with no pictures (a finished run removes them once the master
  // passes QA) is offered but off, with the reason, and one click re-runs it so its pictures are kept.
  import type { CompareStage, RunRequest } from '../lib/types';

  import { stepName } from '../lib/stepNames';

  const ALL = ['skin', 'bokeh', 'render'];
  let {
    stages, stage, onstage, onrerun, busy = false,
  }: { stages: CompareStage[] | null; stage: string; onstage: (stage: string) => void; onrerun: (run: RunRequest) => void; busy?: boolean } = $props();

  // not known yet (the list is loading, or an older server): every stage, as before
  const rows = $derived<CompareStage[]>(stages ?? ALL.map((s) => ({ stage: s, ok: true })));
  const off = $derived(rows.filter((r) => !r.ok));
  const rerun = $derived(off.find((r) => r.run));
  $effect(() => {
    const here = rows.find((r) => r.stage === stage);
    if (here && !here.ok) {
      const ok = rows.find((r) => r.ok);
      if (ok) onstage(ok.stage);
    }
  });
</script>

<select value={stage} aria-label="Stage to compare" onchange={(e) => onstage((e.currentTarget as HTMLSelectElement).value)}>
  {#each rows as r (r.stage)}
    <option value={r.stage} disabled={!r.ok} title={r.ok ? undefined : r.why}>{stepName(r.stage)}{r.ok ? '' : ': no pictures'}</option>
  {/each}
</select>
{#if rerun?.run}
  <button
    class="btn sm"
    disabled={busy}
    title="{off.map((r) => stepName(r.stage)).join(', ')}: {rerun.why}. Re-runs them and keeps the pictures ({rerun.fix})"
    onclick={() => rerun?.run && onrerun(rerun.run)}>Re-run to keep them</button>
{/if}

<style>
  select { height: var(--h-sm); padding: 0 var(--s-3); border: 0; border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-text); font-size: var(--fs-sm); }
</style>
