<script lang="ts">
  // A quick look at a style on somebody's own video: the start of a project, made in this style on this computer. The
  // project stays as it is, nothing is uploaded, and a no leaves nothing behind.
  import { hub } from '../../lib/hub.svelte';
  import { stepDoing } from '../../lib/stepNames';
  import { codeOf, sentence, trouble } from '../../lib/styleWords';
  import type { StyleLook } from '../../lib/types';
  import Icon from '../Icon.svelte';
  interface Project { take: string; name: string }
  /** `version`: the one on the page. `made`: the look's own when it is another one, 0 when they are the same. */
  let { id, version, made = 0, projects, look, onmoved, show = $bindable('mine') }: { id: string; version: number; made?: number; projects: Project[]; look: StyleLook | null; onmoved: () => void; show?: 'mine' | 'sample' } = $props();
  let choosing = $state(false); let take = $state(''); let starting = $state(false); let bad = $state(''); let box = $state<HTMLElement>(); let first = $state(true);
  const nameOf = (t: string) => projects.find((p) => p.take === t)?.name ?? t;
  const busy = $derived(starting || look?.state === 'running');
  /** "the first 30 seconds of Holiday", "all of Holiday" when it is no longer than that. */
  const what = $derived(look ? `${look.seconds < 29.5 ? `The ${Math.round(look.seconds)} seconds` : 'The first 30 seconds'} of ${nameOf(look.take)}` : '');

  const which = $derived(made ? `version ${made} of this style` : 'this style');
  const why = $derived(sentence(look?.error?.message ?? '')); const fix = $derived(sentence(look?.error?.fix ?? ''));

  /** Try it on `which`, or ask on which project first. */
  export async function start(which?: string): Promise<void> {
    if (busy) return;
    if (!which) { take = projects.find((p) => p.take === (look?.take ?? hub.openTake))?.take ?? projects[0]?.take ?? ''; choosing = true; bad = ''; requestAnimationFrame(() => box?.querySelector('select')?.focus()); return; }
    starting = true; bad = ''; first = !hub.trial;
    try { await hub.startTrial(id, which, version); choosing = false; show = 'mine'; hub.playing = ''; requestAnimationFrame(() => box?.focus()); } catch (e) { if (codeOf(e) === 'changed') { choosing = false; onmoved(); return; } const t = trouble(e); bad = `${t.title}. ${t.text}`; take = which; choosing = true; } finally { starting = false; }
  }
  export function close(): void { choosing = false; bad = ''; }
</script>

{#if choosing && look?.state !== 'running'}
  <section class="try" bind:this={box} aria-label="Try it on your video">
    <label for="try-take">On which project?</label>
    <div class="row"><select class="input" id="try-take" bind:value={take}>{#each projects as p (p.take)}<option value={p.take}>{p.name}</option>{/each}</select>
      <button class="btn lg" disabled={starting || !take} onclick={() => start(take)}>{starting ? 'Starting…' : 'Try it'}</button><button class="btn ghost" onclick={close}>Cancel</button></div>
    <p class="quiet">Rushes shows the first 30 seconds in this style. It is made on your own computers, nothing is uploaded, and your project stays as it is.</p>
    {#if bad}<p class="bad" role="alert">{bad}</p>{/if}
  </section>
{:else if look && look.state !== 'stopped'}
  <section class="try" bind:this={box} tabindex="-1" aria-label="Your video in this style" data-testid="try" data-state={look.state}>
    {#if look.state === 'running'}
      <p role="status"><b>{what} in {which}</b></p>
      <div class="bar" role="progressbar" aria-label="Making the look" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(look.part * 100)}><i style:transform="scaleX({Math.max(0.03, look.part)})"></i></div>
      <div class="row"><span class="quiet">{(look.step && stepDoing(look.step)) || 'Reading the start of your video'}. {first ? 'The first look at a project takes longest, the next style is quicker.' : 'Your project stays as it is.'}</span><button class="btn ghost end" onclick={() => void hub.endTrial()}>Stop</button></div>
    {:else if look.state === 'done'}
      <div class="row"><b class="grow" role="status">{what} in {which}</b><span class="seg" role="group" aria-label="What to look at"><button aria-pressed={show === 'mine'} onclick={() => (show = 'mine')}>Your video</button><button aria-pressed={show === 'sample'} onclick={() => (show = 'sample')}>The sample</button></span>{#if projects.length > 1}<button class="btn ghost" onclick={() => start()}>Another project</button>{/if}</div>
      <p class="quiet">A fast look in a small size, without changes you made yourself. Cards are plain boxes here, and finishing touches come with the full edit.</p>
      {#if made}<div class="row"><p class="quiet">This page shows version {version} now. Try it again to see that one.</p><button class="btn ghost end" onclick={() => void hub.endTrial()}>Close this look</button></div>{/if}
    {:else}
      <div role="alert"><p class="bad"><Icon name="warn" size={14} /><span>{what} could not be shown in {which}.{why ? ` ${why}` : ''}</span></p>{#if fix}<p class="quiet">{fix}</p>{/if}</div>
      <div class="row"><button class="btn" disabled={starting} onclick={() => start(look.take)}>Try again</button>{#if projects.length > 1}<button class="btn" onclick={() => start()}>Another project</button>{/if}<button class="btn ghost" onclick={() => void hub.endTrial()}>Close</button></div>
    {/if}
  </section>
{/if}

<style>
  .try { display: grid; gap: var(--s-4); padding: var(--s-6); border-radius: var(--r-md); background: var(--c-raised); }
  .try:focus { outline: none; }
  .input { min-width: 200px; max-width: 100%; border-color: var(--c-line-strong); }
  .row { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); }
  .grow { flex: 1 1 220px; min-width: 0; overflow-wrap: anywhere; } .end { margin-left: auto; }
  .seg { background: var(--c-surface); }
  .bar { height: 3px; overflow: hidden; border-radius: var(--r-xs); background: var(--c-line); }
  .bar i { display: block; width: 100%; height: 100%; background: var(--c-text); transform-origin: left; transition: transform var(--m-progress) var(--ease); }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .row > .quiet { flex: 1 1 240px; }
  .bad { display: flex; gap: var(--s-3); color: var(--c-danger); overflow-wrap: anywhere; } .bad :global(svg) { margin-top: 2px; }
</style>
