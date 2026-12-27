<script lang="ts" module>
  /** What the review picture is played with: a video element, or the planned edit. */
  export interface Playable { readonly paused: boolean; currentTime: number; play(): Promise<void> | void; pause(): void }
</script>

<script lang="ts">
  // The planned edit, playing (#1050): lib/livePlan.ts says what is on screen, lib/boardPlayer.ts plays it. Times here
  // are the plan's, as on the timeline, also while a change makes the edit longer or shorter (`clock`).
  import { onMount, untrack } from 'svelte';
  import { createBoardPlayer, type BoardPlayer } from '../lib/boardPlayer';
  import { clock, liveBoard, rate, type LivePlan, type LiveUrls } from '../lib/livePlan';

  let { plan, now, urls, start = 0, player = $bindable(null), ontimeupdate, onplay, onpause, onclick }: {
    /** The edit as planned, and with the person's changes on top. */
    plan: LivePlan; now: LivePlan; urls: LiveUrls;
    /** Seconds of the plan it opens at. */
    start?: number;
    player?: Playable | null;
    ontimeupdate?: () => void; onplay?: () => void; onpause?: () => void; onclick?: () => void;
  } = $props();
  let host = $state<HTMLDivElement>();
  let p = $state.raw<BoardPlayer | null>(null);
  let waits = $state(false);
  let time = untrack(() => clock(plan, now));
  /** The time that was asked for: a place a change took out plays as the cut that closed over it, and stays asked for. */
  let asked: { plan: number; play: number } | null = untrack(() => ({ plan: start, play: time.toPlay(start) }));
  let shown: LivePlan | null = null;

  /** Where a time of the plan plays: the first frame that is not before it, so a caption is on screen when its own start
   * is asked for, also after a change laid the edit out again. */
  function frameOf(t: number): number {
    const fps = rate(now);
    return Math.ceil(time.toPlay(t) * fps - 0.05) / fps;
  }

  const handle: Playable = {
    get paused() { return !p?.playing; },
    get currentTime() { return at(); },
    set currentTime(t) {
      const play = frameOf(t);
      asked = { plan: t, play };
      p?.seek(play);
    },
    play: () => p?.play(),
    pause: () => p?.pause(),
  };
  function at(): number {
    if (!shown) return asked?.plan ?? 0;
    const t = p?.time ?? 0;
    return asked && Math.abs(asked.play - t) < 1e-6 ? asked.plan : time.toPlan(t);
  }

  onMount(() => {
    const made = createBoardPlayer(host!, { videos: 5 });
    p = made;
    player = handle;
    let was = false;
    const off = made.on((s) => {
      waits = s.waiting;
      if (s.playing !== was) (was = s.playing) ? onplay?.() : onpause?.();
      ontimeupdate?.();
    });
    return () => { off(); made.destroy(); player = null; };
  });
  $effect(() => {
    const [made, next, from] = [p, now, plan];
    if (!made || shown === next) return;
    const t = at(); // the first load goes where somebody already asked to be
    shown = next;
    time = clock(from, next);
    made.load(liveBoard(next, urls));
    const play = made.playing ? time.toPlay(t) : frameOf(t); // a running video is not put on a frame
    if (Math.abs(play - made.time) > 1e-3) { asked = { plan: t, play }; made.seek(play); }
  });
</script>

<!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
<div class="live" class:waits style:--ratio={plan.width / plan.height} data-testid="live-player" onclick={() => onclick?.()}><div class="frame" bind:this={host}></div></div>

<style>
  .live { position: absolute; inset: 0; display: grid; place-items: center; background: black; isolation: isolate; container-type: size; }
  .frame { width: min(100cqw, 100cqh * var(--ratio)); overflow: hidden; container-type: size; aspect-ratio: var(--ratio); }
</style>
