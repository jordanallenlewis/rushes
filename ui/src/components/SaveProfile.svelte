<script lang="ts">
  // "Save as…": a profile is saved under a name of its own. A name that exists is replaced only when the button says
  // so, and a built-in profile's name is never taken.
  import { sentence } from '../lib/conversation';
  import { plainError } from '../lib/plainError';
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { ApiError } from '../lib/api';
  import { nameProblem, profileSlug, type ProfileDraft } from '../lib/profileStyle';
  import Icon from './Icon.svelte';

  let { draft, basedOn, builtIn, existing, onclose, onsaved }: { draft: ProfileDraft; basedOn?: string; builtIn: string[]; existing: string[]; onclose: () => void; onsaved: (name: string, draft: ProfileDraft) => void } = $props();
  // svelte-ignore state_referenced_locally
  let name = $state(String(draft.answers.name ?? ''));
  let saving = $state(false); let said = $state(''); let clash = $state(false);
  let dialog: HTMLDivElement; let input: HTMLInputElement;
  const slug = $derived(profileSlug(name));
  const taken = $derived(clash || existing.includes(slug));
  const problem = $derived(nameProblem(name, builtIn) || (basedOn && taken ? 'Choose a name that is still free.' : ''));
  const replaces = $derived(!problem && taken);

  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    input.focus(); input.select();
    return () => requestAnimationFrame(() => opener?.isConnected && opener.focus());
  });

  async function save(e: SubmitEvent) {
    e.preventDefault();
    if (problem || saving) return;
    saving = true; said = '';
    const next: ProfileDraft = { answers: { ...draft.answers, name: name.trim() }, set: draft.set };
    try {
      const r = basedOn ? await app.client.profileCopy(name.trim(), basedOn)
        : await app.client.profileSave(next.answers, replaces, next.set);
      onsaved(r.name, next);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && !replaces) clash = true;
      else { const { text, fix } = plainError(err); said = err instanceof ApiError ? `${sentence(text)} ${sentence(fix)}`.trim() : 'The profile could not be saved.'; }
    } finally { saving = false; }
  }
  function keys(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onclose(); return; }
    if (e.key === 'Tab') {
      const items = [...dialog.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled])')];
      const at = items.indexOf(document.activeElement as HTMLElement);
      items[e.shiftKey ? (at <= 0 ? items.length - 1 : at - 1) : at === items.length - 1 ? 0 : at + 1]?.focus();
      e.preventDefault();
      return;
    }
    // a key typed here is for this dialog, never a shortcut of the screen under it
    if (!e.ctrlKey && !e.metaKey) e.stopPropagation();
  }
</script>

<div class="smoke scrim" role="presentation" onclick={onclose}></div>
<div class="save dialog" bind:this={dialog} role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="sp-title" onkeydown={keys}>
  <form onsubmit={save} novalidate>
    <h2 id="sp-title">Save profile as</h2>
    <p class="about">{#if basedOn}The copy follows changes to {basedOn}. Services stay off until you choose one.{:else}A profile is one file. Choose it by this name when you start a project.{/if}</p>
    <label class="field">
      <span class="label">Name</span>
      <input class="input" bind:this={input} bind:value={name} type="text" autocomplete="off" spellcheck="false" maxlength="80" aria-describedby="sp-result" aria-invalid={!!problem} oninput={() => { clash = false; said = ''; }} />
    </label>
    <p id="sp-result" class="result" class:bad={!!problem || !!said} class:warn={!problem && !said && replaces} role="status" aria-live="polite">
      {#if problem}<Icon name="warn" size={14} /><span>{problem}</span>
      {:else if said}<Icon name="warn" size={14} /><span>{said}</span>
      {:else if replaces}<Icon name="warn" size={14} /><span>A profile named <span class="mono">{slug}</span> exists. Saving replaces it.</span>
      {:else}<span>Saved as <span class="mono">{slug}.toml</span></span>{/if}
    </p>
    <div class="actions">
      <button type="button" class="btn ghost" onclick={onclose}>Cancel</button>
      <button type="submit" class="btn primary" disabled={!!problem || saving}>{saving ? 'Saving…' : replaces ? 'Replace' : 'Save'}</button>
    </div>
  </form>
</div>

<style>
  .scrim { z-index: 60; }
  .save { position: fixed; z-index: 61; top: 50%; left: 50%; translate: -50% -50%; width: min(480px, calc(100vw - var(--s-8))); padding: var(--s-7); }
  h2 { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  .about { margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .field { display: grid; gap: var(--s-2); margin-top: var(--s-6); }
  .field .input { width: 100%; border-color: var(--c-line-strong); }
  .result { display: flex; align-items: start; gap: var(--s-3); min-height: var(--lh-md); margin-top: var(--s-4); color: var(--c-muted); overflow-wrap: anywhere; }
  .result.warn { color: var(--c-warning); }
  .result.bad { color: var(--c-danger); }
  .result :global(svg) { flex: none; margin-top: 2px; }
  .actions { display: flex; align-items: center; justify-content: flex-end; gap: var(--s-4); margin-top: var(--s-6); }
</style>
