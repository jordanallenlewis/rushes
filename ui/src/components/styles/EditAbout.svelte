<script lang="ts">
  // What people read about a style of yours, changed without a new version. The style itself stays as it is.
  import { app } from '../../lib/app.svelte';
  import { focusTrap } from '../../lib/focusTrap';
  import { problemsOf, trouble } from '../../lib/styleWords';
  import type { SharedStyle } from '../../lib/types';
  import Icon from '../Icon.svelte';
  import ToAccount from './ToAccount.svelte';
  let { style, onclose, ondone }: { style: SharedStyle; onclose: () => void; ondone: () => Promise<void> } = $props();
  const MOST = 6;
  // svelte-ignore state_referenced_locally
  let good_for = $state(style.good_for);
  // svelte-ignore state_referenced_locally
  let not_for = $state(style.not_for);
  // svelte-ignore state_referenced_locally
  let videos = $state((style.videos ?? []).map((v) => ({ title: v.title, url: v.url })));
  let busy = $state(false); let bad = $state(''); let you = $state(false);
  const links = $derived(style.takes?.videos === true);
  async function send(e: SubmitEvent) {
    e.preventDefault(); if (busy) return;
    busy = true; bad = ''; you = false;
    const kept = videos.map((v) => ({ title: v.title.trim(), url: v.url.trim() })).filter((v) => v.url || v.title);
    try { await app.client.styleDescribe(style.id, { good_for: good_for.trim(), not_for: not_for.trim(), ...(links ? { videos: kept } : {}) }); await ondone(); onclose(); app.toast('ok', 'Everyone reads the new text now.'); } catch (err) { const t = trouble(err); you = t.kind === 'you'; bad = [t.kind === 'other' ? t.text : `${t.title}. ${t.text}`, ...problemsOf(err)].join(' '); } finally { busy = false; }
  }
  function add() { videos = [...videos, { title: '', url: '' }]; const n = videos.length; requestAnimationFrame(() => document.getElementById(`ea-url-${n - 1}`)?.focus()); }
</script>

<div class="smoke scrim" role="presentation" onclick={onclose}></div>
<div class="edit dialog" role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="ea-title" use:focusTrap={onclose}>
  <form onsubmit={send} novalidate>
    <h2 id="ea-title">What people read</h2>
    <p class="quiet">Public at once, for the style as it is. A new version is not needed.</p>
    <label><span>Good for</span><input class="input" data-first bind:value={good_for} maxlength="200" /></label>
    <label><span>Not for</span><input class="input" bind:value={not_for} maxlength="200" /></label>
    {#if links}
      <fieldset><legend>Videos you made with it</legend>
        <p class="quiet">Public pages of your videos. Nothing of them loads here before somebody opens one.</p>
        {#each videos as v, i (i)}
          <div class="video"><input class="input" id="ea-url-{i}" type="url" aria-label="Address of video {i + 1}" placeholder="https://" maxlength="300" autocomplete="off" spellcheck="false" bind:value={v.url} /><input class="input" aria-label="Title of video {i + 1}" placeholder="Title" maxlength="100" bind:value={v.title} /><button type="button" class="btn icon ghost" aria-label="Take video {i + 1} out" onclick={() => (videos = videos.filter((_, n) => n !== i))}><Icon name="x" /></button></div>
        {/each}
        {#if videos.length < MOST}<button type="button" class="btn" onclick={add}><Icon name="plus" size={14} />Add a video</button>{/if}
      </fieldset>
    {/if}
    {#if bad}<p class="bad" role="alert">{bad}</p>{#if you}<ToAccount />{/if}{/if}
    <div class="acts"><button type="button" class="btn ghost" onclick={onclose}>Cancel</button><button class="btn primary" disabled={busy}>{busy ? 'Publishing…' : 'Publish the text'}</button></div>
  </form>
</div>

<style>
  .scrim { z-index: 60; }
  .edit { position: fixed; z-index: 61; top: 50%; left: 50%; translate: -50% -50%; width: min(560px, calc(100vw - var(--s-8))); max-height: calc(100dvh - var(--s-8)); overflow: auto; padding: var(--s-7); }
  form { display: grid; gap: var(--s-6); }
  label { display: grid; gap: var(--s-3); }
  .input { width: 100%; border-color: var(--c-line-strong); }
  fieldset { display: grid; justify-items: start; gap: var(--s-4); min-width: 0; margin: 0; padding: 0; border: 0; } legend { margin-bottom: var(--s-2); padding: 0; }
  .video { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr) auto; align-items: center; gap: var(--s-3); width: 100%; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .bad { color: var(--c-danger); }
  .acts { display: flex; justify-content: flex-end; gap: var(--s-4); }
  @media (max-width: 600px) { .video { grid-template-columns: minmax(0, 1fr) auto; } .video > input:nth-child(2) { grid-row: 2; } }
</style>
