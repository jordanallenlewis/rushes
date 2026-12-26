<script lang="ts">
  // What people gave this style: what it does well and what could be better, then each rating. One's own style has none.
  import { app } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { ASPECTS, KINDS, problemsOf, trouble, when } from '../../lib/styleWords';
  import type { SharedStyle } from '../../lib/types';
  import Icon from '../Icon.svelte';
  import SignIn from './SignIn.svelte';
  import ToAccount from './ToAccount.svelte';
  import Stars from './Stars.svelte';
  let { style, onchanged, onreport }: { style: SharedStyle; onchanged: () => Promise<void>; onreport: (what: { type: 'rating'; id: string; name: string }) => void } = $props();
  const mine = $derived(style.ratings.find((r) => r.handle === hub.handle));
  const own = $derived(style.handle === hub.handle);
  const offline = $derived(!!style.copy_of);
  const named = (yes: (a: SharedStyle['aspects'][number]) => boolean) => style.aspects.filter(yes).map((a) => ASPECTS[a.aspect] ?? a.aspect);
  const good = $derived(named((a) => a.well > a.badly)); const worse = $derived(named((a) => a.badly >= a.well && a.badly > 0));
  /** Somebody can say how good a style is once they have used it: as one of their styles, in a finished video, or in a quick look. */
  const videos = $derived(style.used?.videos ?? 0);
  const knows = $derived(!!mine || videos > 0 || !!style.used?.tried || style.yours.length > 0);
  /** A rating is about the version somebody used, which may not be the newest any more. */
  const about = $derived(style.used?.version || style.version);
  const writing = $derived(!offline && style.takes?.writing !== false);
  const usedFor = (k: string | undefined) => ({ camera: 'someone on camera', screen: 'a screen recording', narrated: 'a voice over pictures', vertical: 'a short' })[k ?? ''] ?? '';
  let kind = $state(''); let open = $state(false); let stars = $state(0); let votes = $state<Record<string, string>>({}); let well = $state(''); let better = $state(''); let busy = $state(false); let bad = $state(''); let you = $state(false);
  let form = $state<HTMLElement>(); let parts = $state(false);
  function start() {
    stars = mine?.stars ?? 0; votes = { ...(mine?.aspects ?? {}) }; well = mine?.good ?? ''; better = mine?.better ?? ''; kind = mine?.kind ?? ''; bad = ''; open = true; parts = Object.keys(votes).length > 0;
    requestAnimationFrame(() => form?.querySelector<HTMLElement>('input, button')?.focus());
  }
  const vote = (k: string, v: string) => { const next = { ...votes }; if (next[k] === v) delete next[k]; else next[k] = v; votes = next; };
  async function send(e: SubmitEvent) {
    e.preventDefault(); if (!stars || busy) return;
    busy = true; bad = ''; you = false;
    try { await app.client.styleRate(style.id, { version: about, stars, aspects: votes, good: well.trim(), better: better.trim(), ...(style.takes?.rating_kind && kind ? { used_for: kind } : {}) }); open = false; await onchanged(); app.toast('ok', 'Your rating is public. Thank you.'); } catch (err) { const t = trouble(err); you = t.kind === 'you'; bad = [`${t.title}. ${t.text}`, ...problemsOf(err)].join(' '); } finally { busy = false; }
  }
  async function remove() { try { await app.client.styleUnrate(style.id); await onchanged(); app.toast('ok', 'Your rating is gone.'); } catch (e) { app.toast('error', trouble(e).title, trouble(e).text); } }
</script>

<section aria-labelledby="st-ratings">
  <div class="head"><h2 id="st-ratings">Ratings</h2><Stars rating={style.rating} long />
    {#if !own && writing && knows && !open}<button class="btn" onclick={start}>{mine ? 'Change your rating' : 'Rate it'}</button>{/if}</div>
  {#if good.length || worse.length}
    <dl class="sums">{#if good.length}<div><dt>Does well</dt><dd>{good.join(', ')}</dd></div>{/if}{#if worse.length}<div><dt>Could be better</dt><dd>{worse.join(', ')}</dd></div>{/if}</dl>
  {/if}
  {#if !own && writing && !open && !mine}<p class="quiet" data-testid="rate-when">{videos ? `You finished ${videos === 1 ? 'a video' : `${videos} videos`} with it. Others would like to know how it went.` : knows ? 'You have used it. Others would like to know how it went.' : 'You can rate it once you have tried or used it.'}</p>{/if}
  {#if own}<p class="quiet">This is your style. Others rate it; you can answer them in the comments.</p>{/if}
  {#if open}
    <div bind:this={form}>
      {#if !hub.handle}<SignIn why="Sign in to rate a style. Your rating is public, with your handle." /><button class="btn ghost" onclick={() => (open = false)}>Not now</button>
      {:else}
        <form onsubmit={send} aria-label="Your rating">
          <fieldset class="stars"><legend>How good is it?</legend>
            <div>{#each [1, 2, 3, 4, 5] as n (n)}<label class:on={n <= stars}><input type="radio" name="stars" value={n} bind:group={stars} /><Icon name="star" size={20} /><span class="sr-only">{n} of 5</span></label>{/each}</div></fieldset>
          {#if style.takes?.rating_kind}<fieldset class="kinds"><legend>What did you use it for? (optional)</legend><div>{#each KINDS.slice(1) as k (k.id)}<label class:on={kind === k.id}><input type="radio" name="used-for" value={k.id} bind:group={kind} />{k.label}</label>{/each}</div></fieldset>{/if}
          <label class="text"><span>What does it do well? (optional)</span><textarea class="input" rows="2" maxlength="500" bind:value={well}></textarea></label>
          <label class="text"><span>What could be better? (optional)</span><textarea class="input" rows="2" maxlength="500" bind:value={better}></textarea></label>
          <details bind:open={parts}><summary>Rate single parts, such as captions or sound (optional)</summary>
            <div class="votes">{#each Object.entries(ASPECTS) as [k, label] (k)}<div role="group" aria-label={label}><span>{label}</span><span class="seg"><button type="button" aria-pressed={votes[k] === 'well'} onclick={() => vote(k, 'well')}>Good</button><button type="button" aria-pressed={votes[k] === 'badly'} onclick={() => vote(k, 'badly')}>Could be better</button></span></div>{/each}</div></details>
          {#if bad}<p class="bad" role="alert">{bad}</p>{#if you}<ToAccount />{/if}{/if}
          <div class="acts"><button class="btn lg" disabled={!stars || busy}>{busy ? 'Sending…' : 'Publish my rating'}</button><button type="button" class="btn ghost" onclick={() => (open = false)}>Cancel</button><span class="quiet">Public, as {hub.handle}{about !== style.version ? `, about version ${about}, the one you used` : ''}</span></div>
        </form>
      {/if}
    </div>
  {/if}
  {#if style.ratings.length}
    <ul class="list">
      {#each style.ratings as r (r.id)}
        <li><div class="who"><b>{r.handle}</b><span class="given num"><Icon name="star" size={12} />{r.stars}<span class="sr-only"> of 5</span></span><span>{when(r.rated_at)}{r.version !== style.version ? `, version ${r.version}` : ''}{usedFor(r.kind) ? `, used for ${usedFor(r.kind)}` : ''}</span>
            {#if r.handle === hub.handle}<button class="btn sm ghost" onclick={remove}>Remove</button>{:else if !offline}<button class="btn sm ghost" aria-label="Report the rating of {r.handle}" onclick={() => onreport({ type: 'rating', id: r.id, name: `the rating of ${r.handle}` })}>Report</button>{/if}</div>
          {#if r.good}<p>{r.good}</p>{/if}{#if r.better}<p><span class="quiet">Could be better:</span>{' '}{r.better}</p>{/if}</li>
      {/each}
    </ul>
  {:else if !own && !open}<p class="quiet">{offline ? 'Ratings are shown when the site can be reached.' : 'Nobody has said anything yet.'}</p>{/if}
</section>

<style>
  section { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-5); }
  .head { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-5); min-height: var(--h-md); }
  .head .btn { margin-left: auto; }
  .sums { display: grid; gap: var(--s-3); margin: 0; }
  .sums div { display: flex; gap: var(--s-5); }
  .sums dt { flex: none; width: 108px; color: var(--c-muted); }
  .sums dd { margin: 0; }
  form { display: grid; gap: var(--s-7); padding: var(--s-6); border-radius: var(--r-md); background: var(--c-raised); }
  fieldset { min-width: 0; margin: 0; padding: 0; border: 0; }
  legend { margin-bottom: var(--s-4); padding: 0; }
  .kinds div { display: flex; flex-wrap: wrap; gap: var(--s-2); }
  .kinds label { position: relative; display: inline-flex; align-items: center; height: var(--h-md); padding: 0 var(--s-5); border-radius: var(--r-sm); background: var(--c-surface); color: var(--c-muted); cursor: pointer; }
  .kinds label.on { background: var(--c-hover); color: var(--c-text); }
  .kinds label:has(:focus-visible) { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  .kinds input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
  @media (pointer: coarse) { .kinds label { height: var(--h-touch); } }
  .stars div { display: flex; margin-left: calc(var(--s-4) * -1); }
  .stars label { position: relative; display: grid; place-items: center; width: 40px; height: 40px; border-radius: var(--r-sm); color: var(--c-line-strong); cursor: pointer; }
  .stars label.on { color: var(--c-text); }
  .stars label.on :global(svg) { fill: currentColor; }
  .stars input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
  .stars label:focus-within { outline: 2px solid var(--c-text); }
  summary { cursor: pointer; }
  .votes { margin-top: var(--s-5); display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: var(--s-3) var(--s-9); }
  .votes > div { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); }
  .votes .seg { background: var(--c-surface); }
  .text { display: grid; gap: var(--s-3); }
  textarea.input { width: 100%; height: auto; padding: var(--s-4); border-color: var(--c-line-strong); resize: vertical; }
  .acts { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); }
  .quiet, .who { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .bad { color: var(--c-danger); }
  .list { display: grid; margin: 0; padding: 0; list-style: none; }
  .list li { display: grid; gap: var(--s-2); padding: var(--s-5) 0; border-top: 1px solid var(--c-line); overflow-wrap: anywhere; }
  .who { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); }
  .who b { color: var(--c-text); font-size: var(--fs-md); font-weight: 550; }
  .who .btn { margin-left: auto; color: var(--c-muted); }
  .given :global(svg) { fill: currentColor; }
  .given { display: inline-flex; align-items: center; gap: var(--s-1); color: var(--c-text); }
</style>
