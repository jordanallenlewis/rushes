<script lang="ts">
  import { untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { ThumbnailIdea, ThumbnailInfo } from '../lib/outputs';
  import type { Session } from '../lib/session.svelte';

  let { s, card, ideas, live, reload }: {
    s: Session; card: ThumbnailInfo; ideas: ThumbnailIdea[]; live: boolean; reload: () => Promise<void>;
  } = $props();
  const layouts = new Map([
    ['object', 'One object'], ['detail', 'Marked detail'], ['number', 'Large number'],
    ['contrast', 'Contrasting words'], ['frame', 'Frame without words'],
  ]);
  const initial = untrack(() => card);
  let idea = $state(initial.idea ?? '');
  let text = $state(initial.text ?? '');
  let layout = $state(initial.design ?? 'object');
  let frame = $state<number | undefined>(initial.take_t ?? undefined);
  let busy = $state(false);
  const changed = $derived(idea !== initial.idea || text !== initial.text || layout !== initial.design || frame !== (initial.take_t ?? undefined));

  function selectIdea(value: string) {
    const choice = ideas.find((i) => i.question === value);
    idea = value;
    layout = choice?.layout ?? initial.design ?? 'object';
    text = choice?.words ?? initial.text ?? '';
    frame = choice?.at ?? initial.take_t ?? undefined;
  }

  async function save(restore = false) {
    if (busy || live || !card.slot) return;
    const change: Record<string, string | number> = {};
    if (!restore) {
      if (idea !== initial.idea) change.idea = idea;
      if (text !== initial.text || change.idea) change.text = text.trim();
      if (layout !== initial.design || change.idea) change.layout = layout;
      const suggested = change.idea ? ideas.find(i => i.question === idea)?.at : initial.take_t;
      if (frame != null && frame !== suggested) change.frame = frame;
    }
    busy = true;
    try {
      const result = await app.client.chooseThumbnail(s.take, s.profile, card.slot, change);
      void s.edits.refresh();
      if (!result.written) {
        app.toast('ok', 'Saved for the next run');
        return;
      }
      await app.client.rerun(s.take, s.profile, 'thumbnails');
      app.toast('ok', `Remaking thumbnail ${card.slot}`);
      await s.refreshRun();
      await reload();
    } catch (error) { app.error(error, 'Could not remake this thumbnail'); }
    finally { busy = false; }
  }
</script>

<form onsubmit={(e) => { e.preventDefault(); void save(); }}>
  <fieldset disabled={live || busy}>
    <legend>Edit thumbnail {card.slot}</legend>
    <div class="fields">
      <label>Idea
        <select value={idea} onchange={(e) => selectIdea(e.currentTarget.value)}>
          <option value={initial.idea}>{initial.idea}</option>
          {#each ideas.filter(i => i.question !== initial.idea && layouts.has(i.layout)) as choice}
            <option value={choice.question}>{choice.question}</option>
          {/each}
        </select>
      </label>
      <label>Words
        <input type="text" maxlength="60" bind:value={text} placeholder="No words" oninput={() => { if (layout === 'frame') layout = 'object'; }} />
      </label>
      <label>Layout
        <select bind:value={layout} onchange={(e) => { if (e.currentTarget.value === 'frame') text = ''; }}>
          {#if initial.design && !layouts.has(initial.design)}
            <option value={initial.design}>{initial.design === 'scene' ? 'Staged scene' : 'Before and after'}</option>
          {/if}
          {#each [...layouts] as [key, name]}<option value={key}>{name}</option>{/each}
        </select>
      </label>
      <label>Frame in recording (s)
        <input type="number" min="0" max="1000000" step="any" bind:value={frame} placeholder="Automatic" />
      </label>
    </div>
    <div class="actions">
      <button type="submit" class="btn primary" disabled={!changed}>Remake thumbnail {card.slot}</button>
      <button type="button" class="btn ghost" onclick={() => void save(true)}>Restore original</button>
    </div>
    {#each card.notices ?? [] as note}
      {#if note.includes('kept its original picture')}<p role="status">{note}</p>{/if}
    {/each}
  </fieldset>
</form>

<style>
  form { margin-top: var(--s-8); border-top: 1px solid var(--c-line); padding-top: var(--s-6); }
  fieldset { margin: 0; padding: 0; border: 0; min-width: 0; }
  legend { padding: 0; font-weight: 600; margin-bottom: var(--s-5); }
  .fields { display: grid; gap: var(--s-5); grid-template-columns: repeat(auto-fit, minmax(min(100%, 15rem), 1fr)); }
  label { display: grid; min-width: 0; gap: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  select, input { width: 100%; min-width: 0; min-height: var(--h-touch); border-radius: var(--r-sm); border: 1px solid var(--c-line); padding: var(--s-3); background: var(--c-surface); color: var(--c-text); font: inherit; }
  .actions { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3); margin-top: var(--s-6); }
  p { color: var(--c-warning); }
</style>
