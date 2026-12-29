<script lang="ts">
  // One decision about the whole video: two or three options from the footage. An option shows its picture and plays its
  // seconds the way the video would show them, or the start of the video with its music; choosing one is an edit like any other.
  import { tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { createBoardPlayer, type BoardPlayer } from '../lib/boardPlayer';
  import { clock, playBoard, resolve, type Decision, type Option } from '../lib/storyboard';
  import Icon from './Icon.svelte';

  let { b, d, disabled = false, onpick }: { b: BoardSession; d: Decision; disabled?: boolean; onpick: (o: Option) => void } = $props();
  let playing = $state<string | null>(null);
  let screen = $state<HTMLElement>();
  let player: BoardPlayer | null = null;

  const HEAR_S = 12; // of the start of the video, for an option about the sound
  const quoted = (names: string[]) => names.map((n) => (/[“]/.test(n) ? n : `“${n}”`)).join(', ');
  const now = $derived(b.now?.seconds ?? 0);

  function stop() {
    player?.destroy();
    player = null;
    playing = null;
  }
  $effect(() => stop);
  async function play(o: Option) {
    if (playing === o.id) return stop();
    stop();
    if (!(o.show || o.hear) || !b.doc || !b.answer) return;
    const entries = { ...b.entries };
    for (const c of o.set) {
      if ('drop' in c) delete entries[c.entry];
      else entries[c.entry] = c.to;
    }
    const then = resolve(b.doc, b.answer.words, entries);
    const part = o.show && then.parts.find((p) => p.id === o.show!.part);
    if (o.show && !part) return;
    playing = o.id;
    await tick();
    if (!screen || playing !== o.id) return;
    const alone = part ? { ...then, seconds: part.s, parts: [{ ...part, keep: true, from: 0, n: 1, join: 'end' }] } : then;
    const end = Math.min(alone.seconds, part ? Infinity : HEAR_S) - 0.05;
    const p = (player = createBoardPlayer(screen));
    let began = false;
    p.on((s) => {
      if (s.playing) began = true;
      if (began && s.time >= end && player === p && (o.hear || !s.playing)) setTimeout(() => { if (player === p) stop(); });
    });
    p.load(playBoard(b.doc, alone, b.answer, b.media, o.hear ?? null));
    void Promise.resolve(p.play()).catch((e) => { stop(); app.error(e, 'Could not play this part'); });
  }
</script>

<ul>
  {#each d.options as o (o.id)}
    {@const picture = o.show ? b.poster(o.show.part) : null}
    {@const length = o.show && b.now?.parts.find((p) => p.id === o.show!.part)?.s}
    <li class:pictured={!!picture} class:heard={!!o.hear} class:playing={playing === o.id}>
      {#if picture}
        <button class="picture" aria-label="{playing === o.id ? 'Stop' : 'Play'}: {o.short}" onclick={() => play(o)}>
          {#if playing === o.id}<span class="screen" bind:this={screen}></span>{:else}<img src={picture.src} style:filter={picture.filter} alt="" />{/if}
          <span class="play num"><Icon name={playing === o.id ? 'pause' : 'play'} size={14} />{length ? clock(Math.max(1, Math.round(length))) : ''}</span>
        </button>
      {/if}
      {#if o.hear}
        <button class="picture" aria-label="{playing === o.id ? 'Stop' : 'Listen'}: {o.short}" title="The start of your video with this" onclick={() => play(o)}>
          {#if playing === o.id}<span class="screen" bind:this={screen}></span><span class="play"><Icon name="pause" size={14} /></span>{:else}<Icon name="play" size={16} />{/if}
        </button>
      {/if}
      <button class="pick" {disabled} onclick={() => onpick(o)}>
        <span class="name">{o.label}</span>
        <span class="why">{#if o.recommended}<b>My pick.</b>{' '}{/if}{o.why[0].toUpperCase() + o.why.slice(1)}</span>
        {#if d.id !== 'length' && Math.abs(o.seconds - now) >= 1}<span class="why num">The video is then {clock(o.seconds)} long</span>{/if}
        {#if o.loses.length}<span class="note">Your change to {quoted(o.loses)} goes with it</span>{/if}
        {#if o.keeps.length}<span class="note">Stays as you set it: {o.keeps.join(', ')}</span>{/if}
      </button>
    </li>
  {/each}
</ul>

<style>
  ul { display: flex; flex-direction: column; gap: var(--s-3); margin: var(--s-2) 0; padding: 0; list-style: none; }
  li { overflow: hidden; border: 1px solid var(--c-line); border-radius: var(--r-sm); }
  .pictured { display: grid; grid-template-columns: 104px minmax(0, 1fr); }
  .heard { display: grid; grid-template-columns: var(--h-touch) minmax(0, 1fr); }
  .heard .picture { display: grid; place-items: center; border-right: 1px solid var(--c-line); }
  .heard .picture:hover { background: var(--c-hover); }
  .heard.playing .picture { border-right: 0; }
  .playing:is(.pictured, .heard) { grid-template-columns: minmax(0, 1fr); }
  .picture { position: relative; display: block; width: 100%; min-height: 64px; padding: 0; border: 0; background: var(--c-bg); color: var(--c-text); font: inherit; cursor: pointer; }
  .picture img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
  .playing .picture { aspect-ratio: 16 / 9; max-height: 30dvh; }
  .screen { position: absolute; inset: 0; }
  .play { position: absolute; left: var(--s-2); bottom: var(--s-2); display: inline-flex; align-items: center; gap: var(--s-1); padding: var(--s-1) var(--s-2); border-radius: var(--r-sm); background: var(--c-bg); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .pick { display: grid; gap: var(--s-1); width: 100%; min-height: var(--h-touch); align-content: center; padding: var(--s-3) var(--s-4); border: 0; background: transparent; color: var(--c-text); font: inherit; text-align: left; overflow-wrap: anywhere; cursor: pointer; }
  .pick:hover:not(:disabled), .picture:hover .play { background: var(--c-hover); }
  .pick:disabled { color: var(--c-muted); cursor: default; }
  .name { font-weight: 500; }
  .why, .note { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .why b, .note { color: var(--c-text); font-weight: 500; }
</style>
