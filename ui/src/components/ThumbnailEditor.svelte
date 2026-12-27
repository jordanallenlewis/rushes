<script lang="ts">
  import { untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { ThumbnailIdea, ThumbnailInfo } from '../lib/outputs';
  import { fmtTime } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';

  let { s, card, ideas, frames, original, live, reload }: {
    s: Session; card: ThumbnailInfo; ideas: ThumbnailIdea[]; live: boolean; reload: () => Promise<void>;
    frames: { at: number; picture: Promise<string | null> }[]; original: string;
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
  const change = $derived.by(() => {
    const fields: Record<string, string | number> = {};
    if (idea !== (initial.idea ?? '')) fields.idea = idea;
    if (text !== (initial.text ?? '') || fields.idea) fields.text = text.trim();
    if (layout !== (initial.design ?? 'object') || fields.idea) fields.layout = layout;
    const suggested = fields.idea ? ideas.find(i => i.question === idea)?.at : initial.take_t;
    if (frame != null && frame !== suggested) fields.frame = frame;
    return fields;
  });
  const changed = $derived(Object.keys(change).length > 0);
  let preview = $state('');
  let status = $state('');
  $effect(() => {
    const slot = card.slot;
    if (!slot || !changed || live) {
      preview = status = '';
      return;
    }
    const fields: Record<string, string | number> = { text: text.trim() };
    if (layouts.has(layout)) fields.layout = layout;
    if (frame != null) fields.frame = frame;
    const controller = new AbortController();
    status = 'Updating preview…';
    const timer = setTimeout(async () => {
      try {
        const image = await app.client.thumbnailPreview(s.take, s.profile, slot, fields, controller.signal);
        if (controller.signal.aborted) return;
        preview = image;
        status = 'Frame preview';
      } catch (error) {
        if (controller.signal.aborted) return;
        preview = '';
        status = (error as Error).message;
      }
    }, 120);
    return () => { clearTimeout(timer); controller.abort(); };
  });

  function selectIdea(value: string) {
    const choice = ideas.find((i) => i.question === value);
    idea = value;
    layout = choice?.layout ?? initial.design ?? 'object';
    text = choice?.words ?? initial.text ?? '';
    frame = choice?.at ?? initial.take_t ?? undefined;
  }

  async function save(restore = false) {
    if (busy || live || !card.slot || (!restore && !changed)) return;
    busy = true;
    try {
      const result = await app.client.chooseThumbnail(s.take, s.profile, card.slot, restore ? {} : change);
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
    <div class="edit">
      <figure>
        <img src={preview || original} alt="Thumbnail {card.slot} {preview ? 'preview' : 'as saved'}" />
        <figcaption role="status">{status || 'Saved picture'}</figcaption>
      </figure>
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
    </div>
    {#if frames.length}
      <fieldset class="suggestions">
        <legend>Suggested frames</legend>
        <div class="strip">
          {#each frames as choice (choice.at)}
            {#await choice.picture then image}
              {#if image}
                <button type="button" aria-pressed={frame === choice.at} aria-label="Use frame at {choice.at} seconds" onclick={() => frame = choice.at}>
                  <img src={image} alt="" />
                  {fmtTime(choice.at, true)}
                </button>
              {/if}
            {/await}
          {/each}
        </div>
      </fieldset>
    {/if}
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
  .edit { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 20rem), 1fr)); gap: var(--s-5); align-items: start; }
  figure { margin: 0; min-width: 0; }
  img { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: contain; background: var(--c-raised); border-radius: var(--r-sm); }
  figcaption, .suggestions legend { color: var(--c-muted); font-size: var(--fs-sm); font-weight: 400; }
  figcaption { margin-top: var(--s-2); }
  .fields { display: grid; gap: var(--s-5); grid-template-columns: repeat(2, minmax(0, 1fr)); }
  label { display: grid; min-width: 0; gap: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  select, input { width: 100%; min-width: 0; min-height: var(--h-touch); border-radius: var(--r-sm); border: 1px solid var(--c-line); padding: var(--s-3); background: var(--c-surface); color: var(--c-text); font: inherit; }
  .suggestions { margin-top: var(--s-5); }
  .suggestions legend { margin-bottom: var(--s-2); }
  .strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 5.25rem), 1fr)); gap: var(--s-4); }
  .strip button { display: grid; gap: var(--s-2); max-width: 10rem; padding: 0; border: 0; background: none; color: var(--c-muted); font-size: var(--fs-sm); font-variant-numeric: tabular-nums; }
  .strip button:is(:hover, [aria-pressed='true']) { color: var(--c-text); }
  .strip button[aria-pressed='true'] img { outline: 2px solid var(--c-accent); outline-offset: 2px; }
  .actions { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3); margin-top: var(--s-6); }
  p { color: var(--c-warning); }
</style>
