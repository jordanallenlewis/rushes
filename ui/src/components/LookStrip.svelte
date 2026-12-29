<script lang="ts">
  import { msg } from '../lib/locale';
  import { untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { subtitleChange } from '../lib/changes';
  import { cameras, captions, cameraChoices, cameraSettings, captionSettings, chooseLook, sampleWords, type LookFrame, type Camera, type Caption, type Comparison } from '../lib/lookFrame';
  import type { Session } from '../lib/session.svelte';
  import type { ReviewPack } from '../lib/types';
  import LookPicture from './LookPicture.svelte';

  let { s, pack, at, preview = $bindable(null), onshow, enabled, disabled }: {
    s: Session; pack: ReviewPack; at: number; preview: Comparison | null;
    onshow: (t: number) => void; enabled: boolean; disabled: boolean;
  } = $props();
  let frame = $state.raw<LookFrame>();
  let failed = $state(false);
  let showCaptions = $state(false);
  let active = $state(false);
  const options = $derived(frame ? cameraChoices(frame) : []);
  const values = $derived({ ...frame?.settings, ...s.feedbackFile().profile });
  const style = $derived(values['camoverlay.style'] as Camera);
  const camera = $derived<Camera>(values['bokeh.enabled'] && options.includes('blur') ? 'blur' :
    values['camoverlay.enabled'] && options.includes(style) ? style : 'original');
  const caption = $derived<Caption>(values['captions.highlight'] === 'spoken' ? 'spoken' : values['captions.box'] ? 'clean' : 'bold');
  const sample = $derived(sampleWords(pack, frame?.at ?? 0, s.changes));
  const picture = $derived<Comparison | null>(frame ? { frame, camera, caption: enabled ? caption : null, ...sample } : null);
  const version = $derived([s.edits.view?.undo, s.live.plan?.stamps.cut].join('/'));
  $effect(() => {
    const take = s.take, profile = s.profile;
    // After Apply or undo, compare against the newly saved settings, even if the drawer stayed open.
    void version;
    active = failed = false;
    preview = null;
    frame = undefined;
    // Freeze a single comparison moment. Never request frames on playback ticks.
    const t = untrack(() => Math.max(0, Math.min(at || 0.5, pack.runtime - 1 / pack.out_fps)));
    const request = new AbortController();
    app.client.lookFrame(take, profile, t, request.signal).then(f => {
      if (!request.signal.aborted) frame = f;
    }).catch(() => { if (!request.signal.aborted) failed = true; });
    return () => request.abort();
  });
  $effect(() => { if (active) preview = picture; });
  function choose(kind: 'camera' | 'caption', id: Camera | Caption) {
    const f = frame;
    if (!f) return;
    onshow(f.at);
    active = true;
    s.edit((fb, changes) => {
      if (kind === 'camera') return { fb, changes: chooseLook(changes, f, kind, cameras[id as Camera], cameraSettings(id as Camera, !!f.cam)) };
      const next = chooseLook(changes, f, kind, captions[id as Caption], captionSettings(id as Caption));
      if (!enabled) {
        const base = s.edits.view?.captions;
        const rest = next.filter(c => c.id !== 'profile:captions.burn');
        if (!base?.burn || base.mode === 'off') rest.push(subtitleChange({ 'captions.burn': true, ...(base?.mode === 'off' ? { 'captions.mode': 'running' } : {}) }));
        return { fb, changes: rest };
      }
      return { fb, changes: next };
    });
    preview = picture;
  }
</script>

{#if picture}
  {#if options.length > 1 && sample.words.length}
    <div class="seg" role="group" aria-label={msg('look.compare')}>
      <button aria-pressed={!showCaptions} onclick={() => (showCaptions = false)}>{msg('look.camera')}</button>
      <button aria-pressed={showCaptions} onclick={() => (showCaptions = true)}>{msg('look.captions')}</button>
    </div>
  {/if}
  {#if preview}
    <p role="status">{camera === 'blur' && frame?.cam ? msg('look.full') : msg('look.approximate')}</p>
  {:else if !frame?.mask && options.length > 1}<p>{msg('look.mask')}</p>{/if}
  <div class="looks">
    {#if options.length > 1 && !showCaptions}
      <div role="group" aria-label={msg('look.camera')}>
        {#each options as id (id)}
          <button type="button" {disabled} aria-pressed={camera === id} onclick={() => choose('camera', id)}>
            <span><LookPicture small picture={{ ...picture, camera: id, caption: null }} /></span>{cameras[id]}
          </button>
        {/each}
      </div>
    {:else if sample.words.length}
      <div role="group" aria-label={msg('look.captionLooks')}>
        {#each Object.keys(captions) as key (key)}
          {@const id = key as Caption}
          <button type="button" disabled={disabled || !!s.edits.view?.captions?.lock} aria-pressed={enabled && caption === id} onclick={() => choose('caption', id)}>
            <span><LookPicture small picture={{ ...picture, caption: id }} /></span>{captions[id]}
          </button>
        {/each}
      </div>
    {/if}
  </div>
{:else if !failed}<p role="status">{msg('look.preparing')}</p>{/if}

<style>
  .looks, .looks [role="group"] { display: flex; gap: var(--s-3); }
  .looks { flex: 1 0 100%; min-width: 0; overflow-x: auto; padding: var(--s-2); scrollbar-width: thin; scroll-snap-type: x proximity; }
  .looks [role="group"] { width: 100%; }
  .looks button { flex: 1; min-width: 85px; max-width: 170px; }
  .looks button { padding: 0; border: 0; background: transparent; color: var(--c-muted); font-size: var(--fs-sm); white-space: normal; align-self: start; scroll-snap-align: start; }
  button span { display: block; overflow: hidden; width: 100%; aspect-ratio: 16 / 9; margin-bottom: var(--s-2); border-radius: var(--r-sm); outline: 1px solid var(--c-line-strong); transition: transform var(--m-fast) var(--ease); }
  button:hover, button[aria-pressed="true"] { color: var(--c-text); }
  button:hover span { outline-color: var(--c-text); }
  button[aria-pressed="true"] span { outline: 2px solid var(--c-you); outline-offset: 1px; }
  button:active span { transform: scale(.97); }
  p { margin: 0; color: var(--c-muted); font-size: var(--fs-sm); text-wrap: pretty; }
</style>
