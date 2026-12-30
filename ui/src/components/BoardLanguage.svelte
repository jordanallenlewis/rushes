<script lang="ts">
  import { msg } from '../lib/locale';
  import type { CaptionFont, LanguageChoice, SpeechLanguage } from '../lib/storyboard';
  import { suggestions } from '../lib/noticeSources.svelte';
  import { captionPacks } from '../lib/suggest';

  let { langs, fonts, fixed = false, saved, busy = false, readOnly = false, onread }: {
    langs: Record<string, SpeechLanguage>; fixed?: boolean; busy?: boolean; readOnly?: boolean;
    fonts?: Record<string, CaptionFont>;
    saved?: string;
    onread: (choice: LanguageChoice) => void;
  } = $props();

  const codes = ['ar', 'zh-Hans', 'zh-Hant', 'en', 'fr', 'de', 'hi', 'id', 'it', 'ja', 'ko', 'pt', 'ru', 'es', 'tr'];
  const names = new Intl.DisplayNames(['en'], { type: 'language' });
  function name(code: string) {
    try { return names.of(code) ?? code; } catch { return code; }
  }
  function label(row: SpeechLanguage) {
    if (!row.confirmed) return row.detected ? `Possibly ${name(row.detected)}. Please confirm.` : 'Language unclear. Please choose one.';
    const source = row.requested !== 'auto' ? fixed ? msg('taste.fixedLanguage') : row.requested === saved ? 'saved with this project' : 'your choice' : row.detected ? 'heard automatically' : 'from the transcript';
    return `${name(row.confirmed)}, ${source}`;
  }

  let selected = $state('');
  let editing = $state(false);
  let code = $state('');
  const files = $derived(Object.keys(langs).filter(file => !langs[file].silent));
  $effect(() => {
    const needed = fonts ? Object.values(fonts).filter(f => !f.key && f.pack).map(f => f.pack) : captionPacks(files.map(f => langs[f].confirmed));
    if (!readOnly && needed.length) void suggestions.offer([...new Set(needed)]);
  });
  const file = $derived(files.includes(selected) ? selected : files.find(f => !langs[f].confirmed) ?? files[0]);
  const row = $derived(langs[file]);
  const mixed = $derived(new Set(files.map(f => langs[f].confirmed)).size > 1);
  const protectedSpeech = $derived(mixed || !/^en(-|$)/i.test(row?.confirmed ?? ''));
  const options = $derived([...new Set([...codes, row?.detected, row?.confirmed].filter(Boolean))]);
  function change() {
    code = row.confirmed === 'zh' ? 'zh-Hans' : row.confirmed || row.detected || '';
    editing = true;
  }
</script>

{#if row}
  <div class="speech">
    {#if files.length > 1}
      <select class="input" aria-label="Recording" value={file} onchange={e => { selected = e.currentTarget.value; editing = false; }}>
        {#each files as f (f)}<option value={f}>{f} · {langs[f].confirmed ? name(langs[f].confirmed) : 'Unclear'}</option>{/each}
      </select>
    {/if}
    <span role="status">{label(row)}</span>
    {#if !fixed && !readOnly}
      {#if editing}
        <select class="input" aria-label="Spoken language" bind:value={code}>
          {#if !code}<option value="" disabled>Choose a language</option>{/if}
          <option value="auto">Detect automatically</option>
          {#each options as tag (tag)}<option value={tag}>{name(tag)}</option>{/each}
        </select>
        <button class="btn sm" disabled={busy || !code} onclick={() => { onread({ file, code }); editing = false; }}>Read again</button>
        <button class="btn sm ghost" onclick={() => editing = false}>Cancel</button>
      {:else}
        <button class="btn sm" onclick={change}>{row.confirmed ? 'Change language' : 'Choose language'}</button>
      {/if}
    {/if}
  </div>
  {#if protectedSpeech}
    <p class="muted">{mixed ? 'Check the language for each recording. ' : ''}Rushes transcribes speech and makes captions. Automatic retake and filler removal works only in English. We kept all your takes.</p>
  {/if}
  {#if fonts?.[file]?.key === ''}
    <p class="muted">Rushes cannot show these letters yet. Get the caption font or use separate subtitles.</p>
  {/if}
{/if}

<style>
  .speech { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3); }
  select { max-width: 100%; min-width: 0; }
  p { max-width: 82ch; margin: 0; }
</style>
