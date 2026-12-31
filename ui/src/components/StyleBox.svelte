<script lang="ts">
  // Keep focus in the multiline message box while moving through installed styles.
  import { tick } from 'svelte';
  import { styleIn } from '../lib/styleMention';
  import type { ProfileRow } from '../lib/types';
  import Icon from './Icon.svelte';

  let { text = $bindable(''), box = $bindable(), enabled, profiles, submit, placeholder, describedby }: {
    text: string; box?: HTMLTextAreaElement; enabled: boolean; profiles: () => Promise<ProfileRow[]>; submit: () => void;
    placeholder: string; describedby?: string;
  } = $props();

  const id = $props.id();
  let rows = $state<ProfileRow[]>([]);
  let loading = $state(false);
  let failed = $state(false);
  let caret = $state<number | null>(null);
  let index = $state(0);
  let list = $state<HTMLUListElement>();
  const tag = $derived(enabled ? styleIn(text) : null);
  const editing = $derived(enabled && caret !== null ? styleIn(text, caret) : null);
  const query = $derived(editing?.name.toLowerCase() ?? '');
  const choices = $derived(editing ? rows.filter(p => p.name !== 'base' && p.name.toLowerCase().startsWith(query)) : []);
  const selected = $derived(choices[index]);
  const hint = $derived(loading ? 'Loading tastes…' : failed ? 'Could not load tastes. Type # to try again.' :
    choices.length ? `${choices.length} available. Use the arrow keys and Enter to choose a taste, or Escape to close.` : 'No matching tastes.');

  $effect(() => {
    if (selected) list?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest' });
  });

  async function suggest() {
    if (!box || !enabled) return;
    caret = box.selectionStart === box.selectionEnd ? box.selectionStart : null;
    index = 0;
    if (caret === null || !styleIn(box.value, caret) || loading || rows.length) return;
    loading = true;
    try {
      rows = await profiles();
      failed = false;
    } catch { failed = true; } finally { loading = false; }
  }

  async function replace(value: string, at: number) {
    caret = null;
    text = value;
    await tick();
    box?.focus();
    box?.setSelectionRange(at, at);
  }
  function choose(name: string) {
    if (!editing) return;
    const token = /\s/.test(name) ? `#"${name}"` : '#' + name;
    const before = text.slice(0, editing.start) + token;
    const after = text.slice(editing.end);
    void replace(before + after, before.length);
  }
  function key(e: KeyboardEvent) {
    if (e.isComposing || e.shiftKey) return;
    if (editing) {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        caret = null;
        return;
      }
      if (loading && !editing.name && e.key === 'Enter') { e.preventDefault(); return; }
      if (selected && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
        e.preventDefault();
        index = (index + (e.key === 'ArrowDown' ? 1 : -1) + choices.length) % choices.length;
        return;
      }
      if (selected && (e.key === 'Enter' || e.key === 'Tab')) {
        e.preventDefault();
        choose(selected.name);
        return;
      }
    }
    if (e.key === 'Enter') { e.preventDefault(); caret = null; submit(); }
  }
</script>

{#if tag?.name && !editing}
  <button type="button" class="chip" aria-label="Remove taste #{tag.name}" onclick={() => tag && replace(tag.without, Math.min(tag.start, tag.without.length))}>
    <span>#{tag.name}</span><Icon name="x" size={12} />
  </button>
{/if}
<div class="field">
  <span class="sr-only" id="{id}-hint">Type # to choose a taste for this request.</span>
  <span class="sr-only" role="status">{editing ? hint : tag?.name ? `Taste #${tag.name} in message` : ''}</span>
  {#if editing}
    <div class="popup">
      {#if choices.length}
        <ul class="menu-list" bind:this={list} id="{id}-styles" role="listbox" aria-label="Tastes">
          {#each choices as row, i (row.name)}
            <!-- svelte-ignore a11y_click_events_have_key_events (keyboard selection stays in the textarea) -->
            <li role="option" id="{id}-style-{i}" aria-selected={index === i}
              onmousedown={e => e.preventDefault()} onclick={() => choose(row.name)}>
              <span>#{row.name}</span>
            </li>
          {/each}
        </ul>
      {:else}
        <p>{hint}</p>
      {/if}
    </div>
  {/if}
  <textarea bind:this={box} bind:value={text} rows="2" maxlength="2000" data-agent-box aria-label="Message to Rushes"
    aria-describedby={describedby ?? (enabled ? id + '-hint' : undefined)} aria-autocomplete={enabled ? 'list' : undefined}
    aria-haspopup={enabled ? 'listbox' : undefined}
    aria-controls={selected ? id + '-styles' : undefined} aria-activedescendant={selected ? id + '-style-' + index : undefined}
    {placeholder} oninput={suggest} onclick={suggest} onblur={() => caret = null}
    onkeyup={e => { if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) void suggest(); }} onkeydown={key}></textarea>
</div>

<style>
  .field { position: relative; }
  textarea { display: block; width: 100%; min-height: 48px; max-height: 30dvh; padding: 0; resize: none; field-sizing: content; color: inherit; background: transparent; border: 0; font: inherit; outline: none; }
  textarea::placeholder { color: var(--c-faint); }
  .popup { position: absolute; bottom: calc(100% + var(--s-2)); width: 100%; z-index: 2; border-radius: var(--r-sm); background: var(--c-raised); box-shadow: var(--e-pop); border: 1px solid var(--c-line); }
  ul { list-style: none; max-height: min(30dvh, 14rem); overflow-y: auto; overscroll-behavior: contain; }
  li { flex: none; cursor: pointer; }
  li[aria-selected="true"] { background: var(--c-hover); box-shadow: inset 2px 0 var(--c-accent); }
  p { padding: var(--s-3); color: var(--c-muted); }
  .chip { max-width: 100%; border: 0; background: var(--c-hover); cursor: pointer; margin-bottom: var(--s-2); }
  span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  @media (pointer: coarse) { .menu-list [role="option"], .chip { min-height: var(--h-touch); } }
</style>
