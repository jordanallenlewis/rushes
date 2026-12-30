<script lang="ts">
  import { styleHref } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { sayFacts, styleName } from '../../lib/styleWords';
  import type { StyleCard } from '../../lib/types';
  import SaveStyle from './SaveStyle.svelte';
  import Stars from './Stars.svelte';
  import StyleMedia from './StyleMedia.svelte';
  let { style, saved = false, website = false }: { style: StyleCard; saved?: boolean; website?: boolean } = $props();
  let pointed = $state(false); let focused = $state(false);
  const have = $derived(Object.values(hub.state?.profiles ?? {}).some((v) => v.startsWith(`${style.id}@`)));
  const uid = $props.id();
</script>

<li class="tile" data-style={style.id} onpointerenter={(e) => { if (e.pointerType === 'mouse') pointed = true; }} onpointerleave={() => (pointed = false)}>
  {#key style.version}<StyleMedia {style} wanted={pointed || focused} />{/key}
  <a href={styleHref(style.id)} aria-describedby="{uid}-d" onfocus={(e) => (focused = e.currentTarget.matches(':focus-visible'))} onblur={() => (focused = false)}>{styleName(style.name)}</a>
  <p id="{uid}-d">{sayFacts(style.facts) || style.description || 'No description'}</p>
  <SaveStyle {style} small />
  {#if saved}
    <div class="origins">
      {#if hub.isSaved(style.id)}<span class="chip">On this computer</span>{/if}
      {#if website}<span class="chip">From the website</span>{/if}
    </div>
  {/if}
  <div class="by"><span class="who">{style.handle}</span><Stars rating={style.rating} />{#if have}<span class="have">You have it</span>{/if}</div>
</li>

<style>
  .tile { position: relative; display: grid; grid-template-columns: minmax(0, 1fr); align-content: start; gap: var(--s-2); min-width: 0; }
  a { display: block; margin-top: var(--s-3); overflow: hidden; color: var(--c-text); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); text-decoration: none; text-overflow: ellipsis; white-space: nowrap; }
  a::after { content: ''; position: absolute; z-index: 1; inset: 0; border-radius: var(--r-md); }
  a:focus-visible { outline: none; }
  a:focus-visible::after { outline: 2px solid var(--c-focus); outline-offset: 4px; }
  .tile:hover a { text-decoration: underline; text-underline-offset: 3px; text-decoration-thickness: 1px; }
  p { color: var(--c-text); }
  .origins { display: flex; flex-wrap: wrap; gap: var(--s-2); margin: var(--s-2) 0; }
  .by { display: flex; align-items: center; gap: var(--s-5); min-width: 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .who { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .have { margin-left: auto; white-space: nowrap; }
</style>
