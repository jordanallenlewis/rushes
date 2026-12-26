<script lang="ts">
  // What a style does, without a word about files or setting names: what was measured on its sample, the things people
  // notice, and everything it sets when somebody wants to know.
  import { saidBy, saySettings } from '../../lib/styleSettings';
  import { sayMeasured, sayWhat } from '../../lib/styleWords';
  import type { StyleFacts, StyleSetting } from '../../lib/types';
  /** `gone`: settings of it that this Rushes does not know. */
  let { facts, measured, settings, gone = [] }: { facts: StyleFacts; measured?: Record<string, number>; settings?: StyleSetting[]; gone?: string[] } = $props();
  /** Cut by movement and sound, a style does nothing about pauses and words said twice. */
  const silent = $derived(settings?.some((s) => s.key === 'cut.engine' && s.value === 'highlights'));
  const rows = $derived(silent ? [{ key: 'cut.engine', what: 'Cuts by', value: saidBy('cut.engine', 'highlights') ?? '' }, ...sayWhat(facts).filter((r) => !/^(cut|retakes)\./.test(r.key))] : sayWhat(facts)); const found = $derived(sayMeasured(measured));
  const all = $derived(saySettings(settings ?? [], facts)); const n = $derived(all.groups.reduce((sum, g) => sum + g.rows.length, 0) + all.fine.length);
</script>

<section aria-labelledby="st-does">
  <h2 id="st-does">What it does</h2>
  {#if found.length}<p data-testid="measured"><span class="quiet">Measured on the sample:</span> {found.join(', ')}</p>{/if}
  <dl class="rows">{#each rows as r (r.key)}<div><dt>{r.what}</dt><dd>{r.value}</dd></div>{/each}</dl>
  {#if n}
    <details data-testid="all-settings"><summary>All {n} settings of this style</summary>
      <p class="quiet">This is all that you would get with it. Everything else is as Rushes does it usually.</p>
      {#each all.groups as g (g.name)}
        <h3>{g.name}</h3>
        <dl class="rows">{#each g.rows as r (r.key)}<div><dt>{r.what}</dt><dd>{#if r.swatch}<i class="swatch" style:background={r.swatch}></i>{/if}{r.value}</dd></div>{/each}</dl>
      {/each}
      {#if all.fine.length}
        <h3>Finer points</h3>
        <dl class="fine">{#each all.fine as r (r.key)}<div><dt>{r.what}</dt><dd>{r.value}{#if r.about}<span class="quiet">{r.about}</span>{/if}</dd></div>{/each}</dl>
      {/if}
    </details>
  {/if}
  {#if gone.length}<p class="quiet" data-testid="gone">This Rushes does not know {gone.length === 1 ? 'a setting' : `${gone.length} settings`} of it, so yours can look different there: {gone.join(', ')}</p>{/if}
</section>

<style>
  section { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-4); }
  .rows { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(320px, 100%), 1fr)); column-gap: var(--s-9); margin: 0; }
  .rows > div, .fine > div { display: grid; grid-template-columns: minmax(130px, 2fr) 3fr; gap: var(--s-5); padding: var(--s-3) 0; border-bottom: 1px solid var(--c-line); }
  dt { color: var(--c-muted); } dd { margin: 0; overflow-wrap: anywhere; } dt { overflow-wrap: anywhere; }
  .fine { margin: 0; } .fine .quiet { display: block; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  h3 { margin: var(--s-6) 0 var(--s-2); font-size: var(--fs-md); }
  summary { width: fit-content; cursor: pointer; } details > .quiet { margin-top: var(--s-4); }
  .swatch { display: inline-block; width: 12px; height: 12px; margin-right: var(--s-3); border-radius: var(--r-xs); box-shadow: 0 0 0 1px var(--c-line-strong); vertical-align: -1px; }
  @media (pointer: coarse) { summary { line-height: var(--h-touch); } }
</style>
