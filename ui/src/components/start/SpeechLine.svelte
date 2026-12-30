<script lang="ts">
  // The speech model, before it is needed: its size, its download, and one sentence when it cannot be had. Nothing is
  // shown for an existing model. "Make storyboard" can fetch the reviewed default on first use.
  import { onMount } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { fmtBytes } from '../../lib/home';
  import { leftText } from '../../lib/uploads.svelte';
  import type { SpeechModel } from '../../lib/types';
  import ThinBar from '../ThinBar.svelte';
  import Icon from '../Icon.svelte';
  import { modelLink } from '../../lib/localModels';
  import OwnTranscript from './OwnTranscript.svelte';

  let { take, profile, one, hardware = false, blocked = $bindable('') }: {
    take: string; profile: string; hardware?: boolean;
    /** A transcript belongs to one recording. */
    one: boolean;
    /** Why no video can be made here at all. */
    blocked?: string;
  } = $props();
  let got = $state<SpeechModel | null>(null);
  let pressed = $state(false);
  let requested = $state('');
  let alive = true;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let asked = 0;
  async function look() {
    clearTimeout(timer);
    const mine = ++asked;
    try {
      const now = await app.client.speech(profile, take || undefined);
      if (!alive || mine !== asked) return;
      // The recording list can mount this line again when the upload finishes.
      if (now.state === 'downloading') requested = profile;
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
  async function fetch_() {
    pressed = true;
    requested = profile;
    try { got = await app.client.fetchSpeech(profile); }
    catch (e) { app.error(e, 'The speech model could not be fetched'); }
    finally { pressed = false; }
    void look();
  }
  async function pause() {
    try { got = await app.client.pauseSpeech(profile, !got?.paused); }
    catch (e) { app.error(e, 'Could not change the speech download'); }
    void look();
  }
  async function stop() { requested = ''; try { got = await app.client.stopSpeech(profile); } catch { /* the next look says how it stands */ } void look(); }
  const size = $derived(got?.size ? fmtBytes(got.size) : '');
</script>

{#if got?.transcript_problem}<p role="status">{got.transcript_problem}</p>{/if}
{#if got?.transcript}
  <div class="speech" data-testid="transcript"><p><b>Rushes uses your transcript</b><small>{got.transcript}</small></p><OwnTranscript {take} onused={look} again /></div>
{:else if got?.state === 'ready' && requested === profile}
  <p class="speech" role="status">The speech model is ready.</p>
{:else if got && got.state !== 'ready' && got.state !== 'none'}
  <div class="speech" data-state={got.state} data-testid="speech-model">
    {#if got.state === 'downloading'}
      <div role="status">
        <b>Speech model</b>
        <ThinBar label="The speech model on its way" done={got.done} total={got.total} paused={got.paused}
          text={got.paused ? 'Download paused.' : got.total ? `Downloading ${fmtBytes(got.done ?? 0)} of ${fmtBytes(got.total)}${got.left != null ? `, ${leftText(got.left)}` : ''}` : 'Getting the speech model.'} />
      </div>
      <div class="acts">
        <button class="btn sm" onclick={pause}>{got.paused ? 'Resume' : 'Pause'}</button>
        <button class="btn sm ghost" aria-label="Stop getting the speech model" onclick={stop}>Cancel</button>
      </div>
    {:else if got.state === 'failed'}
      <p role="alert"><span class="icon"><Icon name="warn" size={14} /></span>{got.message}</p>
      <div class="acts"><button class="btn sm" disabled={pressed} onclick={fetch_}>Try again</button>{#if got.one ?? one}<OwnTranscript {take} onused={look} />{/if}</div>
    {:else}
      <p><b>{hardware ? got.name : 'Rushes needs its speech model once'}{size ? `, ${size}` : ''}</b><small>It turns speech into text on this computer. The default model uses the MIT licence and can download on first use. Choose other models before you start.</small></p>
      <button class="btn sm" disabled={pressed} onclick={fetch_}>{hardware ? 'Install' : 'Get it now'}</button>
      {#if got.one ?? one}<div class="acts own"><OwnTranscript {take} onused={look} /></div>{/if}
    {/if}
    {#if app.caps.local_models && got.state !== 'downloading'}
      <div class="acts own"><a class="btn sm ghost" href={app.caps.first_setup ? '#/setup/speech/speech' : modelLink('speech', profile)}>Compare local models</a></div>
    {/if}
  </div>
{/if}

<style>
  .speech { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s-4); padding: var(--s-5) 0; border-top: 1px solid var(--c-line); }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-2); justify-content: flex-end; }
  .speech[data-state='failed'] { grid-template-columns: minmax(0, 1fr); } .speech[data-state='failed'] .acts { justify-content: flex-start; }
  .own { grid-column: 1 / -1; justify-content: flex-start; margin: calc(-1 * var(--s-2)) 0 0 calc(-1 * var(--s-4)); }
  p { margin: 0; } b { display: block; font-weight: 550; }
  small { display: block; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .icon { display: inline-flex; margin-right: var(--s-3); vertical-align: -2px; color: var(--c-warning); }
</style>
