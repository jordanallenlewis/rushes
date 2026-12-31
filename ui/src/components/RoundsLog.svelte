<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { fmtTime } from '../lib/runModel';
  import type { CopilotReport } from '../lib/types';

  let { take, profile, report }: { take: string; profile: string; report: CopilotReport } = $props();
  const rounds = $derived([...(report.loop?.rounds ?? []), ...(report.loop_after?.rounds ?? [])]);
  const kept = $derived(rounds.filter(r => r.kept));
  const tried = $derived(rounds.filter(r => r.repair && !r.kept).length);
  const verdict = $derived(report.verdict);
  const things = (n: number) => (n === 1 ? 'one thing' : `${n} things`);
  const said = $derived.by(() => {
    if (kept.length) return `Rushes looked at its edit again and improved ${things(kept.length)}: ${kept.map(r => r.repair).join('; ')}.`;
    if (tried) return `Rushes looked at its edit again. ${tried === 1 ? 'One change was' : `${tried} changes were`} no better, so nothing changed.`;
    return report.loop || report.loop_after ? 'Rushes looked at its edit again and changed nothing.' : '';
  });
  const now = $derived.by(() => {
    if (!verdict) return '';
    const correct = verdict.correct ? 'The finished video passed its check.' : 'The finished video did not pass its check.';
    if (!verdict.look.pictures) return `${correct} Nobody looked at how it looks.`;
    return `${correct} ${verdict.weak.length ? `Still weak: ${verdict.weak.slice(0, 2).map(w => w.reason).join(' ')}` : 'A fresh look found nothing weak.'}`;
  });
</script>

{#if said || now}
  <section class="rounds" aria-label="What Rushes improved">
    {#if said}<p>{said}</p>{/if}
    {#if now}<p>{now}</p>{/if}
    {#if rounds.length || (verdict?.weak.length ?? 0) > 2}
      <details>
        <summary>Every step</summary>
        <ol>
          {#each rounds as r}
            <li>
              <b>{r.weak}</b> <small class="muted">{fmtTime(r.time, true)} in that draft</small>
              <p>{r.cause}</p>
              <p>{r.repair ? `${r.repair}: ` : ''}{r.kept ? 'kept' : r.result}.{#each r.why ?? [] as w}{' '}{w}{/each}</p>
              {#if r.pictures?.length === 2}
                <div class="pair">
                  {#each r.pictures as p, k}
                    <figure><img src={app.client.roundPicture(take, profile, p)} alt={`${k ? 'After' : 'Before'}: ${r.repair}`} loading="lazy" /><figcaption>{k ? 'After' : 'Before'}</figcaption></figure>
                  {/each}
                </div>
              {/if}
            </li>
          {/each}
        </ol>
        {#each verdict?.weak.slice(2) ?? [] as w}<p>Still weak: {w.reason}</p>{/each}
      </details>
    {/if}
  </section>
{/if}

<style>
  .rounds { padding-block: var(--s-3); border-top: 1px solid var(--c-line); overflow-wrap: anywhere; }
  p { margin: var(--s-2) 0; }
  summary { cursor: pointer; padding-block: var(--s-2); }
  ol { margin: 0; padding-left: 1.25em; }
  li { padding-block: var(--s-2); }
  .pair { display: grid; grid-template-columns: 1fr 1fr; gap: var(--s-2); }
  figure { margin: 0; }
  img { display: block; width: 100%; height: auto; border-radius: var(--r-sm, 6px); }
</style>
