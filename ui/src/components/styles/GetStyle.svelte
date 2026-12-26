<script lang="ts">
  import { app } from '../../lib/app.svelte';
  import { focusTrap } from '../../lib/focusTrap';
  import { codeOf, styleName, trouble } from '../../lib/styleWords';
  import type { SharedStyle } from '../../lib/types';
  import Icon from '../Icon.svelte';
  /** `project`: the one that is waiting for a style or open now, by the name people see. */
  let { style, taken, project = '', onclose, onmoved, ongot }: { style: SharedStyle; taken: string[]; project?: string; onclose: () => void; /** There is another version since: nothing was added. */ onmoved: () => void; ongot: (name: string, use: boolean) => void } = $props();
  // the version somebody read about when they opened this, also when the page behind it has moved on
  // svelte-ignore state_referenced_locally
  const version = style.version;
  // svelte-ignore state_referenced_locally
  const free = (() => { let n = style.name; for (let i = 2; taken.includes(n); i++) n = `${style.name}-${i}`; return n; })();
  let name = $state(free); let busy = $state(false); let said = $state(''); let only = false;
  const slug = $derived(name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 63));
  const problem = $derived(!slug ? 'Give it a name.' : taken.includes(slug) ? `You have a style called ${slug} already. Choose another name.` : '');
  async function save(e: SubmitEvent) {
    e.preventDefault(); if (problem || busy) return;
    const use = !!project && !only;
    busy = true; said = '';
    try { ongot((await app.client.styleGet(style.id, slug, version)).profile, use); } catch (err) { if (codeOf(err) === 'changed') { onmoved(); return; } const t = trouble(err); said = `${t.title}. ${t.text}`; } finally { busy = false; only = false; }
  }
</script>

<div class="smoke scrim" role="presentation" onclick={onclose}></div>
<div class="get dialog" role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="gs-title" use:focusTrap={onclose}>
  <form onsubmit={save} novalidate>
    <h2 id="gs-title">Use {styleName(style.name)}</h2>
    <p class="about">It becomes one of your styles, to choose for any project and to change as you like. You get version {version}, and it never changes by itself.</p>
    {#if project}<p class="about">Your project: <b>{project}</b></p>{/if}
    <label><span>Its name among your styles</span><input class="input" data-first bind:value={name} type="text" autocomplete="off" spellcheck="false" maxlength="63" aria-describedby="gs-said" aria-invalid={!!problem} oninput={() => (said = '')} /></label>
    <p id="gs-said" class="said" class:bad={!!problem || !!said} role="status">{#if problem || said}<Icon name="warn" size={14} />{problem || said}{:else if slug !== name.trim()}Saved as {slug}{/if}</p>
    <div class="acts"><button type="button" class="btn ghost" onclick={onclose}>Cancel</button>{#if project}<button type="button" class="btn" disabled={!!problem || busy} onclick={(e) => { only = true; e.currentTarget.form?.requestSubmit(); }}>Only add it</button><button type="submit" class="btn primary" disabled={!!problem || busy}>{busy ? 'Getting it…' : 'Use it for this project'}</button>{:else}<button type="submit" class="btn primary" disabled={!!problem || busy}>{busy ? 'Getting it…' : 'Add to your styles'}</button>{/if}</div>
  </form>
</div>

<style>
  .scrim { z-index: 60; }
  .get { position: fixed; z-index: 61; top: 50%; left: 50%; translate: -50% -50%; width: min(480px, calc(100vw - var(--s-8))); padding: var(--s-7); }
  h2 { overflow-wrap: anywhere; }
  .about { margin-top: var(--s-3); color: var(--c-muted); }
  label { display: grid; gap: var(--s-3); margin-top: var(--s-7); }
  .input { width: 100%; border-color: var(--c-line-strong); }
  .said { display: flex; gap: var(--s-3); min-height: var(--lh-md); margin-top: var(--s-4); color: var(--c-muted); overflow-wrap: anywhere; }
  .said.bad { color: var(--c-danger); }
  .said :global(svg) { margin-top: 2px; }
  .about b { color: var(--c-text); overflow-wrap: anywhere; }
  .acts { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: var(--s-4); margin-top: var(--s-6); }
  .acts > .btn:not(.primary):not(.ghost) { height: var(--h-md); }
</style>
