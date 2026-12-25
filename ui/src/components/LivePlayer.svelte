<script lang="ts" module>
  /** What the review picture is played with: a video element, or the planned edit. */
  export interface Playable {
    readonly paused: boolean; currentTime: number; play(): Promise<void> | void; pause(): void;
    /** The planned edit: seconds into what a change brought back at `currentTime`, which has no time in the plan. */
    readonly into?: number | null;
    enter?(t: number, into: number): void;
    /** Goes to the first moment of a stretch of the recording that plays; false when none of it is in the edit. */
    find?(from: number, to: number): boolean;
  }
</script>

<script lang="ts">
  // The planned edit, playing (#1050): lib/livePlan.ts says what is on screen, lib/boardPlayer.ts plays it. Times here
  // are the plan's, as on the timeline, also while a change makes the edit longer or shorter (`clock`).
  import { onMount, untrack } from 'svelte';
  import { createBoardPlayer, type BoardPlayer } from '../lib/boardPlayer';
  import { broughtIn, clock, liveBoard, playsAt, rate, recordedAt, type LivePlan, type LiveUrls } from '../lib/livePlan';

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
  let planned: LivePlan | null = null; // the plan `shown` was made of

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
    get into() { return shown && p ? time.into(p.time) : null; },
    enter(t, into) {
      asked = null;
      p?.seek(time.toPlay(t, into));
    },
    find(from, to) {
      const starts = now.pieces.map((x) => x.src0).filter((x) => x > from && x < to);
      const play = [from, ...starts.sort((a, b) => a - b)].map((x) => playsAt(now, x, time.toPlay(at()))).find((x) => x !== null) ?? null;
      if (play === null) return false;
      asked = null;
      p?.seek(play);
      return true;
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
  /** Where the changed edit goes on: at the same second of the recording while it plays, inside what was brought back
   * and when the cut itself was made anew (its times are others); else at the time that was asked for. */
  function goesOn(made: BoardPlayer, next: LivePlan, from: LivePlan): number {
    const t = at(); // the first load goes where somebody already asked to be
    const [old, was, inside] = [shown, made.time, shown ? time.into(made.time) !== null : false];
    const other = !!planned && planned.pieces !== from.pieces && JSON.stringify(planned.pieces) !== JSON.stringify(from.pieces);
    time = clock(from, next);
    if (old && (made.playing || inside || other)) {
      const frame = Math.floor(was * rate(old) + 1e-3) / rate(old);
      const recorded = recordedAt(old, frame);
      const play = recorded === null ? null : playsAt(next, recorded, other ? was : time.toPlay(t));
      if (play !== null) {
        asked = null;
        // on its frames, a running video is where it was between two of them
        return play + (made.playing ? was - frame : 0);
      }
    }
    // a part that opened where somebody stands is what comes next
    const back = !made.playing && old ? broughtIn(from, next).find((b) => Math.abs(b.at - t * rate(from)) < 1.5) : undefined;
    if (back && !broughtIn(from, old!).some((b) => b.at === back.at && b.n >= back.n)) {
      asked = null;
      return back.from / rate(next);
    }
    const play = made.playing ? time.toPlay(t) : frameOf(t); // a running video is not put on a frame
    asked = { plan: t, play };
    return play;
  }
  $effect(() => {
    const [made, next, from] = [p, now, plan];
    if (!made || shown === next) return;
    const play = goesOn(made, next, from);
    [shown, planned] = [next, from];
    made.load(liveBoard(next, urls));
    if (Math.abs(play - made.time) > 1.5 / rate(next) || (!made.playing && Math.abs(play - made.time) > 1e-3)) made.seek(play);
  });
</script>

<!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
<div class="live" class:waits style:--ratio={plan.width / plan.height} data-testid="live-player" onclick={() => onclick?.()}><div class="frame" bind:this={host}></div></div>

<style>
  .live { position: absolute; inset: 0; display: grid; place-items: center; background: black; isolation: isolate; container-type: size; }
  .frame { width: min(100cqw, 100cqh * var(--ratio)); overflow: hidden; container-type: size; aspect-ratio: var(--ratio); }
</style>
