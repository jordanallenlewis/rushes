<script lang="ts">
  import { app } from '../../lib/app.svelte';
  import { focusTrap } from '../../lib/focusTrap';
  import { styleName, trouble } from '../../lib/styleWords';
  import type { SharedStyle } from '../../lib/types';
  import Icon from '../Icon.svelte';
  let { style, taken, keep = false, onclose, ongot }: { style: SharedStyle; taken: string[]; keep?: boolean; onclose: () => void; ongot: (name: string) => void } = $props();
  // svelte-ignore state_referenced_locally
  const free = (() => { let n = style.name; for (let i = 2; taken.includes(n); i++) n = `${style.name}-${i}`; return n; })();
  let name = $state(free); let busy = $state(false); let said = $state('');
  const slug = $derived(name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 63));
  const problem = $derived(!slug ? 'Give it a name.' : taken.includes(slug) ? `You have a profile called ${slug} already. Choose another name.` : '');
  async function save(e: SubmitEvent) {
    e.preventDefault(); if (problem || busy) return;
    busy = true; said = '';
    try { ongot((await app.client.styleGet(style.id, slug)).profile); } catch (err) { const t = trouble(err); said = `${t.title}. ${t.text}`; } finally { busy = false; }
  }
</script>

<div class="smoke scrim" role="presentation" onclick={onclose}></div>
<div class="get dialog" role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="gs-title" use:focusTrap={onclose}>
  <form onsubmit={save} novalidate>
    <h2 id="gs-title">{keep ? 'Keep' : 'Get'} {styleName(style.name)}</h2>
    <p class="about">It becomes a profile of yours, to choose for any project. It never changes by itself.</p>
    <label><span>Name in your profiles</span><input class="input" data-first bind:value={name} type="text" autocomplete="off" spellcheck="false" maxlength="63" aria-describedby="gs-said" aria-invalid={!!problem} oninput={() => (said = '')} /></label>
    <p id="gs-said" class="said" class:bad={!!problem || !!said} role="status">{#if problem || said}<Icon name="warn" size={14} />{problem || said}{:else if slug !== name.trim()}Saved as {slug}{/if}</p>
    <div class="acts"><button type="button" class="btn ghost" onclick={onclose}>Cancel</button><button type="submit" class="btn primary" disabled={!!problem || busy}>{busy ? 'Getting it…' : keep ? 'Keep this style' : 'Get this style'}</button></div>
  </form>
</div>

<style>
  .scrim { z-index: 60; }
  .get { position: fixed; z-index: 61; top: 50%; left: 50%; translate: -50% -50%; width: min(30rem, calc(100vw - var(--s-8))); padding: var(--s-7); }
  h2 { overflow-wrap: anywhere; }
  .about { margin-top: var(--s-3); color: var(--c-muted); }
  label { display: grid; gap: var(--s-3); margin-top: var(--s-7); }
  .input { width: 100%; border-color: var(--c-line-strong); }
  .said { display: flex; gap: var(--s-3); min-height: var(--lh-md); margin-top: var(--s-4); color: var(--c-muted); overflow-wrap: anywhere; }
  .said.bad { color: var(--c-danger); }
  .said :global(svg) { margin-top: 2px; }
  .acts { display: flex; justify-content: flex-end; gap: var(--s-4); margin-top: var(--s-6); }
</style>
