<!--
  One transition of this video: how it looks and how long it lasts. A change is pending like any other in Review and is
  drawn after Apply; back to what the edit says takes the change away again. Until it is drawn the edit can say something
  else than the picture shows: the choice shows the edit. On a piece it is the cut the piece starts with.
-->
<script lang="ts">
  import { JOIN_LOOK, joinStage, joinText, longest, looks, seenRev } from '../lib/joins';
  import { vote } from '../lib/reviewModel';
  import type { Session } from '../lib/session.svelte';
  import type { ChangeFields, JoinStyle, TransitionEntry } from '../lib/types';
  import Select from './Select.svelte';

  let { s, join, title = 'How it looks' }: { s: Pick<Session, 'changes' | 'edit'>; join: TransitionEntry; title?: string } = $props();
  const now = $derived(join.asked ? { ...join, ...join.asked } : join);
  const seen = $derived(seenRev(join));
  const pending = $derived(s.changes.find((c) => c.id === join.id)?.fb);
  const style = $derived<JoinStyle>(pending?.style ?? now.style);
  const secs = $derived(pending?.duration_s ?? (now.duration_s || 0.25));

  function set(next: JoinStyle, seconds: number) {
    const long = Math.round(Math.min(longest(join.join), Math.max(0.05, seconds)) * 100) / 100;
    const same = next === now.style && (next === 'none' || next === 'material' || Math.abs(long - now.duration_s) < 0.005);
    const fb: ChangeFields = next === 'none' || next === 'material' ? { style: next } : { style: next, duration_s: long };
    s.edit((votes, changes) => ({
      fb: votes.votes?.[join.id]?.action === 'reject' ? vote(votes, join, 'reject') : votes, // a reject given before it goes
      changes: [...changes.filter((c) => c.id !== join.id), ...(same ? [] : [{ id: join.id, ...(seen ? { rev: seen } : {}), fb, t: join.out, stage: joinStage(join.join), label: `transition: ${joinText({ ...join, style: next, duration_s: next === 'material' ? join.duration_s : long })}` }])],
    }));
  }
</script>

<div class="join" data-testid="join-choice">
  <span class="label" id="jc-{join.n}">{title}</span>
  <div>
    <Select aria-labelledby="jc-{join.n}" value={style} onchange={(e) => set(e.currentTarget.value as JoinStyle, secs)}>
      {#each looks(join) as l (l)}<option value={l}>{JOIN_LOOK[l]}</option>{/each}
    </Select>
    {#if style !== 'none' && style !== 'material'}
      <label class="long"><input class="input num" type="number" inputmode="decimal" min="0.05" max={longest(join.join)} step="0.05" value={Math.round(secs * 100) / 100} aria-label="Seconds" onchange={(e) => { const v = Number(e.currentTarget.value); if (v > 0) set(style, v); else e.currentTarget.value = String(secs); }} /><span aria-hidden="true">s</span></label>
    {/if}
  </div>
  {#if join.join === 'bumper'}<small>The same for the intro and the outro.</small>{/if}
</div>

<style>
  .join > div { display: flex; align-items: center; gap: var(--s-4); }
  .label { display: block; margin-bottom: var(--s-2); }
  .long { display: inline-flex; align-items: center; gap: var(--s-2); color: var(--c-muted); }
  .long .input { width: 72px; }
  small { color: var(--c-muted); font-size: var(--fs-sm); }
  @media (pointer: coarse) { .long .input { height: var(--h-touch); } }
</style>
