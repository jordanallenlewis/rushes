<!--
  "Make this part of your style?" (#392): after feedback apply, the corrections you repeated across takes that a
  `rushes profile learn` rule turns into a profile change, each with the takes behind it. Accept writes that row into
  your own profile (never a built-in: then only "Not this" is offered); "Not this" is remembered, so the row is not
  offered again for the same evidence. Quiet: nothing shows until `ask` counts an apply, or when no rule fires.
-->
<script lang="ts">
  import { shown } from '../lib/styleModel';
  import type { LearnRow, StyleLearn } from '../lib/types';

  interface LearnClient {
    profileLearn(profile: string): Promise<StyleLearn>;
    profileLearnAnswer(profile: string, body: { accept?: string[]; reject?: string[] }): Promise<StyleLearn & { written?: string[] }>;
  }
  interface Props { profile: string; client: LearnClient; ask: number }
  let { profile, client, ask }: Props = $props();

  let learned = $state<StyleLearn | null>(null);
  let closed = $state(false);
  let said = $state('');
  let problem = $state('');
  $effect(() => {
    const p = profile;
    if (!ask) return;
    let dead = false;
    closed = false; said = ''; problem = '';
    client.profileLearn(p).then((l) => { if (!dead) learned = l; }).catch(() => { if (!dead) learned = null; });
    return () => { dead = true; };
  });
  const rows = $derived((learned?.rows ?? []).filter((r) => r.rule !== 'answer')); // those are asked where they were answered: in the conversation
  async function answer(r: LearnRow, yes: boolean) {
    said = ''; problem = '';
    try {
      await client.profileLearnAnswer(profile, yes ? { accept: [r.key] } : { reject: [r.key] });
      if (learned) learned = { ...learned, rows: learned.rows.filter((x) => x.key !== r.key) };
      said = yes ? `${r.key} is now ${shown(r.proposed)} in ${profile}. The old version is in its history.` : 'Not offered again until the evidence changes.';
    } catch (e) { problem = e instanceof Error ? e.message : 'Could not answer the suggestion.'; }
  }
  const evidence = (r: LearnRow) => `seen in ${r.evidence.takes.length} of ${r.evidence.of} takes: ${r.evidence.takes.join(', ')}`;
</script>

{#if !closed && (rows.length || said || problem)}
  <section class="offer panel" aria-labelledby="so-head" data-testid="style-offer">
    <header><h2 id="so-head">Make this part of your taste?</h2><button class="btn sm ghost" onclick={() => (closed = true)}>Not now</button></header>
    {#if rows.length}
      <p class="note">You made {rows.length === 1 ? 'this correction' : 'these corrections'} on most takes with {profile}.</p>
      <ul>
        {#each rows as r (r.key)}
          <li data-learn={r.key}>
            <span><span class="mono">{r.key}</span> <span class="was">{shown(r.current)}</span> → <span class="now">{shown(r.proposed)}</span></span>
            <small>{r.why}; {evidence(r)}</small>
            <span class="acts">
              {#if learned?.own}<button class="btn sm" onclick={() => answer(r, true)}>Accept</button>{/if}
              <button class="btn sm ghost" onclick={() => answer(r, false)}>Not this</button>
            </span>
          </li>
        {/each}
      </ul>
      {#if !learned?.own}<p class="note">{profile} is built in, so it is not changed. Duplicate it in the Taste Library to keep these.</p>{/if}
    {/if}
    {#if said}<p class="note" role="status">{said}</p>{/if}
    {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
  </section>
{/if}

<style>
  .offer { flex: none; display: flex; flex-direction: column; gap: var(--s-2); margin: var(--s-3) var(--s-4) 0; padding: var(--s-3) var(--s-4); }
  header { display: flex; align-items: center; gap: var(--s-4); }
  h2 { flex: 1; font-size: var(--fs-md); line-height: var(--lh-md); font-weight: var(--fw-md); }
  ul { list-style: none; margin: 0; padding: 0; }
  li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2) var(--s-4); padding: var(--s-2) 0; border-bottom: 1px solid var(--c-line); }
  small, .note { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .bad { color: var(--c-danger); }
  .acts { display: flex; gap: var(--s-3); margin-left: auto; }
  .was { color: var(--c-muted); text-decoration: line-through; }
  .now { color: var(--c-accent); }
</style>
