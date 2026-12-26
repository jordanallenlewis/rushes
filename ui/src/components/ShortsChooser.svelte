<script lang="ts">
  // Choose the Shorts by their first and last sentence (#1074). The sentences stand in the order of the finished video:
  // press the first one, then the last one, then add it. Each change is one step of the history; "Make the Shorts" builds.
  import { needsServer } from '../lib/needsServer.svelte';
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { fmtTime } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';
  import { inside, passage, ranges, saidIn } from '../lib/shorts';
  import type { ShortPlace, ShortsView } from '../lib/types';
  import Icon from './Icon.svelte';

  let { s, readOnly = false, onbuild }: { s: Session; readOnly?: boolean; onbuild?: () => void | Promise<void> } = $props();

  let view = $state.raw<ShortsView | null>(null);
  let failed = $state<string | null>(null);
  let busy = $state(false);
  let first = $state.raw<ShortPlace | null>(null);
  let last = $state.raw<ShortPlace | null>(null);

  const places = $derived(view?.sentences ?? []);
  const picked = $derived(first && last ? passage(places, first.id, last.id) : null);
  const chosen = $derived(view?.chosen ?? []);
  const known = $derived(!!first && !!last && chosen.some((c) => c.from === first!.id && c.to === last!.id));

  async function load() {
    try {
      view = await app.client.shorts(s.take, s.profile);
      failed = null;
    } catch (e) {
      failed = (e as Error).message;
    }
  }
  onMount(() => void load());
  // the sentences move when a build changes the cut
  const built = $derived(s.run.ended ? s.run.run : null);
  let seen: string | null | undefined;
  $effect(() => { if (built !== seen) { if (seen !== undefined && built) void load(); seen = built; } });

  function press(p: ShortPlace) {
    if (readOnly) return;
    if (!first || last || p.t0 < first.t0) { first = p; last = null; }
    else last = p;
  }
  async function save(next: { from: number; to: number }[], say: string) {
    if (busy) return;
    busy = true;
    try {
      view = await app.client.chooseShorts(s.take, s.profile, next);
      first = last = null;
      app.toast('ok', say);
      void s.edits.refresh();
    } catch (e) {
      app.error(e, 'Could not save the Shorts');
    } finally {
      busy = false;
    }
  }
  const add = () => first && last && picked && save([...ranges(chosen), { from: first.id, to: last.id }], 'Short added');
  const drop = (i: number) => save(ranges(chosen).filter((_, k) => k !== i), 'Short removed');
  const length = (c: { t0?: number; t1?: number }) => fmtTime((c.t1 ?? 0) - (c.t0 ?? 0));
  // what is marked is what is saved: a line that plays twice counts where the passage gets shortest
  const from = $derived(picked?.first ?? first);
  const to = $derived(picked?.last ?? last);
  const moved = $derived(!!picked && (picked.first !== first || picked.last !== last));
  const mark = (p: ShortPlace) => (p === from ? 'First' : p === to ? 'Last' : '');
  const within = (p: ShortPlace) => p === from || (!!picked && inside(p, picked));
  const help = $derived(!first ? 'Press the first sentence of a Short.' : !last ? 'Now press the last sentence.' : `This Short is ${length(picked ?? {})} long.${moved ? ' A line you pressed plays twice. The shorter passage is used.' : ''}`);
  // a build helps when there is something to make, or when Rushes picks again
  const makes = $derived(!chosen.length || chosen.some((c) => !c.message));
</script>

<div class="chooser">
  {#if failed}
    <p class="note warn" role="alert">{failed}</p>
    <button class="btn" onclick={load}>Try again</button>
  {:else if !view}
    <p class="note" aria-busy="true">Reading the sentences…</p>
  {:else}
    {#if view.off}<p class="note warn">This style leaves Shorts out, so none is made.</p>{/if}
    <section aria-label="Chosen Shorts">
      <header>
        <h3>{chosen.length ? 'Your Shorts' : 'Rushes picks the Shorts'}</h3>
        {#if view.changed && makes && onbuild && !readOnly && !view.off}
          {#if s.active}<span class="note">In the next build</span>
          {:else}<button use:needsServer class="btn primary" disabled={busy} onclick={() => void onbuild?.()}>Make the Shorts</button>{/if}
        {/if}
      </header>
      {#if !chosen.length}<p class="note">Choose sentences below to make your own.</p>{/if}
      <ol class="mine">
        {#each chosen as c, i (`${c.from}-${c.to}-${i}`)}
          <li>
            <span class="what"><b>Short {i + 1}</b>{#if c.message}<span class="warn"><Icon name="warn" size={14} />{c.message}</span>{:else if c.text}<span class="said">{saidIn(c)}</span>{#if c.note}<span class="said">{c.note}</span>{/if}{/if}</span>
            {#if c.t1 != null}<span class="num len">{length(c)}</span>{/if}
            {#if !readOnly}<button class="btn icon ghost" aria-label="Remove Short {i + 1}" title="Remove" disabled={busy} onclick={() => drop(i)}><Icon name="x" size={14} /></button>{/if}
          </li>
        {/each}
      </ol>
    </section>
    {#if places.length}
      <section class="pick" aria-label="Sentences of the video">
        <header>
          <p class="help" role="status">{help}</p>
          {#if first}<button class="btn ghost" onclick={() => (first = last = null)}>Clear</button>{/if}
          {#if first && last}<button class="btn" disabled={busy || known} onclick={add}>{known ? 'Added' : 'Add Short'}</button>{/if}
        </header>
        <ol class="lines">
          {#each places as p (`${p.id}-${p.t0}`)}
            <li><button class:on={within(p)} aria-pressed={p === from || p === to} disabled={readOnly} onclick={() => press(p)}>
              <span class="num at">{fmtTime(p.t0)}</span><span class="text">{p.text}</span>{#if mark(p)}<span class="chip">{mark(p)}</span>{:else if p.opening}<span class="chip dim">Opening</span>{/if}
            </button></li>
          {/each}
        </ol>
      </section>
    {:else}<p class="note">The sentences show here once the video is cut.</p>{/if}
  {/if}
</div>

<style>
  .chooser { flex: 1; min-height: 0; overflow: auto; display: flex; flex-direction: column; gap: var(--s-7); padding: var(--s-6); }
  .chooser > * { width: 100%; max-width: 860px; margin-inline: auto; }
  header { display: flex; align-items: center; gap: var(--s-4); min-height: var(--h-md); }
  h3, .help { flex: 1; margin: 0; font-size: var(--fs-lg); font-weight: 600; }
  .note { margin: 0; color: var(--c-muted); }
  .note.warn { color: var(--c-warning); }
  ol { list-style: none; margin: 0; padding: 0; }
  .mine li { display: flex; align-items: center; gap: var(--s-4); min-height: var(--h-touch); padding: var(--s-3) 0; border-bottom: 1px solid var(--c-line); }
  .what { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: var(--s-1); overflow-wrap: anywhere; }
  .what b { font-weight: 600; }
  .said, .len { color: var(--c-muted); }
  .warn { display: flex; align-items: baseline; gap: var(--s-3); color: var(--c-warning); }
  .pick header { position: sticky; top: calc(-1 * var(--s-6)); z-index: 1; padding: var(--s-4) 0; background: var(--c-surface); }
  .lines button { display: flex; align-items: baseline; gap: var(--s-5); width: 100%; min-height: var(--h-touch); padding: var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-text); text-align: left; cursor: pointer; }
  .lines button:hover:not(:disabled) { background: var(--c-hover); }
  .lines button.on { background: var(--c-accent-soft); border-radius: 0; }
  .lines button:disabled { cursor: default; }
  .at { flex: none; min-width: 3.5em; color: var(--c-muted); font-size: var(--fs-sm); }
  .text { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .chip.dim { color: var(--c-muted); }
</style>
