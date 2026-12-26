<script lang="ts">
  // The idea, the layout, the words and the picture of one thumbnail (#1075, #1143). Each change is saved at once and makes only this thumbnail again.
  import Icon from './Icon.svelte';
  import { momentOf, momentText, type GoodFrame, type Idea, type Layout, type ThumbnailInfo } from '../lib/outputs';
  import type { ThumbnailChange } from '../lib/types';

  let { number, info, layouts = [], ideas = [], frames, outside, picture, making, onchange }: {
    number: number;
    info: ThumbnailInfo | undefined;
    /** The layouts this video supports and the ideas that were written down; none for a fixed style. */
    layouts?: Layout[];
    ideas?: Idea[];
    frames: GoodFrame[];
    /** A much better picture that is not in the video, when there is one. */
    outside: GoodFrame | null;
    picture: (path: string) => string;
    making: boolean;
    onchange: (change: ThumbnailChange) => void;
  } = $props();

  let words = $state('');
  let moment = $state('');
  // another thumbnail, or the new one: show what it says now
  $effect(() => { void number; words = info?.text ?? ''; moment = ''; });
  const trimmed = $derived(words.trim());
  const changed = $derived(!!trimmed && trimmed !== (info?.text ?? '').trim());
  const at = $derived(momentOf(moment));
  const own = $derived(info?.own ?? []);
  const offered = $derived([...frames.map((f) => ({ ...f, out: false })), ...(outside ? [{ ...outside, out: true }] : [])]);
  const shown = (t: number) => info?.take_t != null && Math.abs(info.take_t - t) < 0.02;
  function saveWords(e: SubmitEvent) {
    e.preventDefault();
    if (changed && !making) onchange({ candidate: number, text: trimmed });
  }
  function saveMoment(e: SubmitEvent) {
    e.preventDefault();
    if (at !== null && !making) onchange({ candidate: number, frame: at });
  }
</script>

<section class="edit" aria-label="Change thumbnail {number}">
  <h3>Thumbnail {number}</h3>
  {#if info?.design && ideas.length}
    <div class="row">
      <label for="thumb-idea">Idea</label>
      <select id="thumb-idea" class="input" disabled={making} value={info.design.idea ?? ''} onchange={(e) => { if (e.currentTarget.value) onchange({ candidate: number, idea: e.currentTarget.value }); }}>
        {#if !ideas.some((i) => i.id === info?.design?.idea)}<option value={info.design.idea ?? ''}>This picture</option>{/if}
        {#each ideas as i (i.id)}<option value={i.id}>{i.words} · {i.layout}</option>{/each}
      </select>
      {#if own.includes('idea')}<button class="btn ghost" type="button" disabled={making} onclick={() => onchange({ candidate: number, idea: null })}>Put the idea back</button>{/if}
    </div>
  {/if}
  {#if info?.design && layouts.length > 1}
    <div class="row top">
      <span class="name" id="thumb-layouts">Layout</span>
      <div class="chips" role="group" aria-labelledby="thumb-layouts">
        {#each layouts as l (l.id)}
          <button class="btn" type="button" title={l.shows} aria-pressed={info.design.format === l.id} disabled={making} onclick={() => { if (info?.design?.format !== l.id) onchange({ candidate: number, format: l.id }); }}>{l.name}</button>
        {/each}
        {#if own.includes('format')}<button class="btn ghost" type="button" disabled={making} onclick={() => onchange({ candidate: number, format: null })}>Put the layout back</button>{/if}
      </div>
    </div>
  {/if}
  <form class="row" onsubmit={saveWords}>
    <label for="thumb-words">Words</label>
    <input id="thumb-words" class="input" type="text" maxlength="80" autocomplete="off" bind:value={words} disabled={making} />
    <button class="btn" type="submit" disabled={!changed || making}>Save words</button>
    {#if own.includes('text')}<button class="btn ghost" type="button" disabled={making} onclick={() => onchange({ candidate: number, text: null })}>Put back</button>{/if}
  </form>
  {#if offered.length}
    <div class="row top">
      <span class="name" id="thumb-frames">Picture</span>
      <ul class="frames" aria-labelledby="thumb-frames">
        {#each offered as f (f.picture)}
          <li>
            <button class="frame" type="button" aria-pressed={shown(f.t)} disabled={making} aria-label="Use the picture at {momentText(f.t)}{f.out ? ', not in the video' : ''}" onclick={() => { if (!shown(f.t)) onchange({ candidate: number, frame: f.t }); }}>
              <img src={picture(f.picture)} alt="" loading="lazy" />
              {#if shown(f.t)}<span class="used"><Icon name="check" size={12} /></span>{/if}
            </button>
            <span class="num when">{momentText(f.t)}{#if f.out}<small>Not in the video</small>{/if}</span>
          </li>
        {/each}
      </ul>
    </div>
  {/if}
  <form class="row" onsubmit={saveMoment}>
    <label for="thumb-moment">Other moment</label>
    <input id="thumb-moment" class="input short num" type="text" inputmode="decimal" placeholder="1:23.4" autocomplete="off" bind:value={moment} disabled={making} aria-invalid={!!moment.trim() && at === null} />
    <button class="btn" type="submit" disabled={at === null || making}>Use this moment</button>
    {#if own.includes('frame')}<button class="btn ghost" type="button" disabled={making} onclick={() => onchange({ candidate: number, frame: null })}>Put the picture back</button>{/if}
  </form>
</section>

<style>
  .edit { display: grid; gap: var(--s-5); margin-top: var(--s-8); padding-top: var(--s-6); border-top: 1px solid var(--c-line); }
  h3 { font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 550; }
  .row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); margin: 0; }
  .row.top { align-items: flex-start; flex-wrap: nowrap; }
  label, .name { flex: none; width: 104px; color: var(--c-muted); font-size: var(--fs-sm); }
  .input { flex: 1 1 200px; min-width: 0; max-width: 480px; }
  .input.short { flex: 0 1 120px; }
  .chips { flex: 1; min-width: 0; display: flex; flex-wrap: wrap; gap: var(--s-3); }
  .chips .btn[aria-pressed='true'] { box-shadow: inset 0 0 0 1px var(--c-text); color: var(--c-text); }
  .frames { flex: 1; min-width: 0; list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(128px, 1fr)); gap: var(--s-4); }
  .frame { position: relative; display: block; width: 100%; padding: 0; border: 0; border-radius: var(--r-sm); overflow: hidden; background: var(--c-raised); outline: 2px solid transparent; outline-offset: 2px; }
  .frame[aria-pressed='true'], .frame:focus-visible { outline-color: var(--c-text); }
  .frame img { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; }
  .frame:disabled img { opacity: 0.5; }
  .used { position: absolute; right: var(--s-2); bottom: var(--s-2); display: grid; place-items: center; padding: var(--s-2); border-radius: var(--r-xs); background: var(--c-media-scrim); color: var(--c-on-media); }
  .when { display: flex; justify-content: space-between; gap: var(--s-3); margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  .when small { color: var(--c-warning); font-size: inherit; }
  @media (max-width: 600px) {
    .row.top { flex-wrap: wrap; }
    .chips { flex-basis: 100%; }
    label, .name { width: 100%; }
    .frames { flex-basis: 100%; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
</style>
