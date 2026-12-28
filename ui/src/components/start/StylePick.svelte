<script lang="ts">
  // The styles as pictures, each drawn from its own settings in the shape that is chosen. What the chosen one does stands
  // in one line below, so the cards stay quiet. On a phone a list: a small picture, the name, one line.
  import { app } from '../../lib/app.svelte';
  import { cleanProfileDescription, groupProfiles, profileName } from '../../lib/home';
  import { hub } from '../../lib/hub.svelte';
  import type { Shape } from '../../lib/start';
  import { legacyCaptions, subtitlesOf, withSubtitles } from '../../lib/subtitles';
  import type { ProfileRow, Subtitles } from '../../lib/types';
  import { shapeOf } from '../../lib/start';
  import Icon from '../Icon.svelte';
  import StyleDrawing from '../styles/StyleDrawing.svelte';

  let { styles, picked, mine, shape, subtitles = null, failed, take, onpick, onagain }: { styles: ProfileRow[] | null; picked: string; /** By the person, not only likely: only that is in the accent. */ mine: boolean; shape: Shape; /** Picked for this video; else each style shows its own. */ subtitles?: Subtitles | null; failed: boolean; take: string; onpick: (name: string) => void; onagain: () => void } = $props();
  const SAYS: Record<string, string> = {
    'talking-head': 'One person talking to the camera: clean cuts and an even sound.', 'screen-tutorial': 'A recorded screen with a voice, and a camera if there is one.',
    'short-vertical': 'Short and quick, with every spoken word marked.', 'voiceover-essay': 'A told story over pictures.', 'news-explainer': 'A clear, brisk explanation.',
    vlog: 'A personal story, tightened.', gameplay: 'Takes out the silences.', 'podcast-2cam': 'A long talk, shown in the wide picture.',
  };
  const says = (p: ProfileRow) => SAYS[p.name] ?? (cleanProfileDescription(p.description) || 'A style of your own.');
  const kind = (name: string) => (/screen|lesson/.test(name) ? 'screen' : /voice|essay/.test(name) ? 'narrated' : 'talk');
  const SIZE = { wide: { 'render.width': 1920, 'render.height': 1080 }, upright: { 'render.width': 1080, 'render.height': 1920, 'captions.max_chars': 18, 'captions.size': 0.056, 'captions.position': 0.708 } };
  const shaped = (p: ProfileRow) => (shapeOf(p.facts) === shape ? (p.facts ?? {}) : { ...p.facts, ...SIZE[shape] });
  const facts = (p: ProfileRow) => !subtitles && legacyCaptions(p.facts) ? shaped(p) : withSubtitles(shaped(p), subtitles ?? subtitlesOf(p.facts));
  const twin = (id: string) => (styles ?? []).filter((p) => profileName(p.name) === profileName(id)).length > 1;
  const groups = $derived(groupProfiles(styles ?? []));
  const headed = $derived((styles?.length ?? 0) > 9 || groups[0]?.name === 'Yours'); // a few need no headings
  const chosen = $derived(styles?.find((p) => p.name === picked));
</script>

<fieldset>
  <legend>Style</legend>
  {#if failed}<p role="alert">The styles could not be loaded. <button class="btn sm" onclick={onagain}>Try again</button></p>
  {:else}
    {#if !styles}<div class="grid" aria-busy="true">{#each [0, 1, 2, 3, 4, 5, 6, 7] as n (n)}<div class="face" aria-hidden="true"><span class="pic skeleton"></span><span class="words"><b class="skeleton line"></b></span></div>{/each}</div>{/if}
    {#each headed ? groups : styles ? [{ name: '', items: groups.flatMap((g) => g.items) }] : [] as g (g.name)}
    <div class="group" role={g.name ? 'group' : undefined} aria-label={g.name || undefined}>{#if g.name}<h3>{g.name}</h3>{/if}<div class="grid">
      {#each g.items as p (p.name)}
        <label class="option"><input type="radio" name="style" value={p.name} class:mine checked={p.name === picked} onchange={() => onpick(p.name)} />
          <span class="face"><span class="pic"><StyleDrawing facts={facts(p)} kind={kind(p.name)} /></span><span class="words"><b>{profileName(p.name)}</b>{#if twin(p.name)}<small class="id">{p.name}</small>{/if}<small class="says">{says(p)}</small></span></span></label>
      {/each}
    </div></div>
    {/each}
    <p class="about"><span>{chosen ? says(chosen) : ''}</span>{#if app.caps.hub}<a class="btn sm ghost" href="#/styles" onclick={() => { hub.forTake = take; hub.forProfile = picked; }}><Icon name="search" size={14} />Find more styles</a>{/if}</p>
  {/if}
</fieldset>

<style>
  fieldset { min-width: 0; margin: 0; padding: 0; border: 0; }
  legend { margin-bottom: var(--s-4); padding: 0; font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: 600; }
  .group + .group { margin-top: var(--s-6); } h3 { margin-bottom: var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); font-weight: 450; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(128px, 1fr)); gap: var(--s-4); }
  .option { position: relative; display: block; min-width: 0; cursor: pointer; }
  input { position: absolute; opacity: 0; inset: 0; width: 100%; height: 100%; margin: 0; cursor: pointer; }
  .face { display: flex; flex-direction: column; gap: var(--s-4); height: 100%; padding: var(--s-4); border-radius: var(--r-md); background: var(--c-raised); transition: box-shadow var(--m-fast) var(--ease), background-color var(--m-fast) var(--ease); }
  .option:hover .face { background: var(--c-hover); }
  input:checked + .face { box-shadow: inset 0 0 0 2px var(--c-text); }
  input.mine:checked + .face { box-shadow: inset 0 0 0 2px var(--c-you); }
  input:focus-visible + .face { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  .pic { display: block; aspect-ratio: 16 / 9; overflow: hidden; border-radius: var(--r-sm); }
  .words { display: flex; flex-direction: column; min-width: 0; }
  b { font-weight: 550; } small { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .says { display: none; }
  .line { display: block; height: var(--lh-md); width: 70%; }
  .about { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--s-4); min-height: var(--h-xs); margin: var(--s-4) 0 0; color: var(--c-muted); }
  @media (max-width: 600px) {
    .grid { grid-template-columns: minmax(0, 1fr); gap: var(--s-2); }
    .face { flex-direction: row; align-items: center; background: transparent; }
    .pic { flex: none; width: 84px; }
    .says { display: block; }
    .about { justify-content: flex-start; } .about span { display: none; }
  }
</style>
