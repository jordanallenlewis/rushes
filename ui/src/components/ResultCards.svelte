<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { openRequest } from '../lib/openRequest.svelte';
  import { fmtTime } from '../lib/runModel';
  import type { Turn, TurnOutput } from '../lib/types';
  import Icon from './Icon.svelte';

  const client = app.client; // of the device this project is on, also when the page has moved on meanwhile

  // What the last turn made (#42): its summary in the past tense and a card per output with the duration and aspect
  // the stages measured. A card opens its output in the Outputs preview; each names the run and the decisions it
  // came from, and a decision opens on Review.
  let { turn, take, profile }: { turn: Turn; take: string; profile: string } = $props();

  function open(o: TurnOutput) {
    openRequest.output = o.path;
    app.go({ view: 'outputs' });
  }
  function decision(id: string) {
    openRequest.decision = id;
    app.go({ view: 'review' });
  }
  const thumb = (o: TurnOutput) => (o.kind === 'thumbnail' ? client.preview(take, profile, o.path) : null);
  const figures = (o: TurnOutput) => [o.duration_s != null ? fmtTime(o.duration_s) : null, o.aspect].filter(Boolean).join(' · ');
</script>

<section class="result" aria-label="What this turn made">
  <p class="summary" data-testid="turn-summary">{turn.summary}</p>
  <ul class="cards">
    {#each turn.outputs as o (o.path)}
      <li class="card">
        <button class="open" onclick={() => open(o)} aria-label="Open {o.label} in the preview">
          <span class="pic" aria-hidden="true">{#if thumb(o)}<img src={thumb(o)} alt="" />{:else}<Icon name={o.kind === 'thumbnail' ? 'image' : 'film'} size={18} />{/if}</span>
          <span class="what"><b>{o.label}</b><span class="num">{figures(o) || 'no measured figures'}</span></span>
        </button>
        <p class="ids">run <span class="mono">{turn.run ?? 'unknown'}</span>{#if turn.decisions.length} · {#each turn.decisions as id, i (id)}{#if i}, {/if}<button class="link mono" onclick={() => decision(id)}>{id}</button>{/each}{/if}</p>
      </li>
    {/each}
  </ul>
</section>

<style>
  .result { display: flex; flex-direction: column; gap: var(--s-4); }
  .summary { font-weight: 500; }
  .cards { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: var(--s-4); }
  .card { display: flex; flex-direction: column; gap: var(--s-2); padding: var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-raised); }
  .open { display: flex; align-items: center; gap: var(--s-4); padding: 0; border: 0; background: transparent; color: var(--c-text); font: inherit; text-align: left; min-height: 44px; }
  .pic { flex: none; display: grid; place-items: center; width: 56px; height: 32px; overflow: hidden; border-radius: var(--r-xs); background: var(--c-hover); color: var(--c-faint); }
  .pic img { width: 100%; height: 100%; object-fit: cover; }
  .what { display: flex; flex-direction: column; min-width: 0; }
  .what .num { color: var(--c-muted); font-size: var(--fs-sm); }
  .ids { color: var(--c-faint); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .link { padding: 0; border: 0; background: transparent; color: var(--c-muted); font-size: var(--fs-sm); text-decoration: underline; }
</style>
