<script lang="ts">
  // The speech model, before it is needed: its size, its download, and one sentence when it cannot be had. Nothing is
  // shown while it is here. "Make storyboard" fetches it by itself, so nobody has to press anything on this line.
  import { onMount } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { fmtBytes } from '../../lib/home';
  import { leftText } from '../../lib/uploads.svelte';
  import type { SpeechModel } from '../../lib/types';
  import Icon from '../Icon.svelte';

  let { take, profile, one, blocked = $bindable('') }: { take: string; profile: string; /** A transcript belongs to one recording. */ one: boolean; /** Why no video can be made here at all. */ blocked?: string } = $props();
  let got = $state<SpeechModel | null>(null);
  let pressed = $state(false);
  let alive = true;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let asked = 0;
  async function look() {
    clearTimeout(timer);
    const mine = ++asked;
    try {
      const now = await app.client.speech(profile, take);
      if (!alive || mine !== asked) return;
      got = now; blocked = now.tools ?? '';
    } catch { /* an older server says nothing about it; what is shown stays */ }
    if (alive && mine === asked && got?.state === 'downloading') timer = setTimeout(look, 700);
  }
  $effect(() => { void profile; void look(); });
  onMount(() => {
    const back = () => { if (!document.hidden) void look(); };
    addEventListener('focus', back);
    return () => { alive = false; clearTimeout(timer); removeEventListener('focus', back); };
  });
  async function fetch_() { pressed = true; try { got = await app.client.fetchSpeech(profile); } catch (e) { app.error(e, 'The speech model could not be fetched'); } finally { pressed = false; } void look(); }
  async function stop() { try { got = await app.client.stopSpeech(profile); } catch { /* the next look says how it stands */ } void look(); }
  let picker = $state<HTMLInputElement | null>(null);
  /** A transcript of the person's own beside the recording: then no model is needed. */
  async function own(file: File | undefined) {
    if (!file) return;
    const ending = /\.(srt|vtt)$/i.exec(file.name)?.[1].toLowerCase();
    if (!ending) { app.toast('error', `${file.name} is not a transcript with times`, 'Choose an .srt or .vtt file.'); return; }
    try { await app.client.uploadWhole(take, new File([file], `transcript.${ending}`), () => undefined); app.toast('info', 'Rushes uses your transcript'); } catch (e) { app.error(e, 'The transcript could not be used'); }
    void look();
  }
  const size = $derived(got?.size ? fmtBytes(got.size) : '');
</script>

{#if got && got.state !== 'ready' && got.state !== 'none'}
  <div class="speech" data-state={got.state} data-testid="speech-model">
    {#if got.state === 'downloading'}
      <p role="status"><b>Getting the speech model</b><small class="num">{got.total ? `${fmtBytes(got.done ?? 0)} of ${fmtBytes(got.total)}` : fmtBytes(got.done ?? 0)}{got.left != null ? `, ${leftText(got.left)}` : ''}</small></p>
      <button class="btn sm ghost" aria-label="Stop getting the speech model" onclick={stop}>Stop</button>
      <progress max={got.total || 1} value={got.total ? (got.done ?? 0) : undefined} aria-label="The speech model on its way"></progress>
    {:else if got.state === 'failed'}
      <p role="alert"><span class="icon"><Icon name="warn" size={14} /></span>{got.message}</p>
      <div class="acts"><button class="btn sm" disabled={pressed} onclick={fetch_}>Try again</button>{#if one}<button class="btn sm ghost" onclick={() => picker?.click()}>Use my own transcript</button>{/if}</div>
      <input bind:this={picker} hidden type="file" accept=".srt,.vtt" aria-label="Transcript file" onchange={(e) => { const f = e.currentTarget.files?.[0]; e.currentTarget.value = ''; void own(f); }} />
    {:else}
      <p><b>Rushes needs its speech model once{size ? `, ${size}` : ''}</b><small>It turns what is said into words, on this computer. “Make storyboard” gets it first.</small></p>
      <button class="btn sm" disabled={pressed} onclick={fetch_}>Get it now</button>
    {/if}
  </div>
{/if}

<style>
  .speech { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s-4); padding: var(--s-5) 0; border-top: 1px solid var(--c-line); }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-2); justify-content: flex-end; }
  .speech[data-state='failed'] { grid-template-columns: minmax(0, 1fr); } .speech[data-state='failed'] .acts { justify-content: flex-start; }
  p { margin: 0; } b { display: block; font-weight: 550; }
  small { display: block; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .icon { display: inline-flex; margin-right: var(--s-3); vertical-align: -2px; color: var(--c-warning); }
  progress { grid-column: 1 / -1; appearance: none; width: 100%; height: 2px; border: 0; background: var(--c-line); }
  progress::-webkit-progress-bar { background: var(--c-line); }
  progress::-webkit-progress-value { background: var(--c-text); }
  progress::-moz-progress-bar { background: var(--c-text); }
</style>
