<!--
  "11 of 12 parts as approved" (#849): what the finished video did with the storyboard the person approved, each
  difference with its reason. Nothing shows for a video that was not made from an approved storyboard.
-->
<script lang="ts">
  import { fileName, matchLine, sentence, type LeftOut, type StoryboardMatch } from '../lib/storyboard';
  import Icon from './Icon.svelte';
  import PluginResult from './PluginResult.svelte';

  interface Props { load: () => Promise<Record<string, unknown>>; run: string; onboard?: () => void }
  let { load, run, onboard }: Props = $props();

  let match = $state<StoryboardMatch | null>(null);
  let without = $state<LeftOut[]>([]);
  $effect(() => {
    void run;
    let dead = false;
    load().then(
      (qa) => {
        if (dead) return;
        const info = qa.info as { storyboard_match?: StoryboardMatch; storyboard_left_out?: LeftOut[] } | undefined;
        match = info?.storyboard_match ?? null;
        without = info?.storyboard_left_out ?? [];
      },
      () => { if (!dead) { match = null; without = []; } }, // no check yet: the video is not finished
    );
    return () => { dead = true; };
  });
  const line = $derived(match ? matchLine(match) : '');
  const wrong = $derived(!!match?.faults);
</script>

{#snippet head()}<span class="mark" class:wrong class:some={!wrong && !!match?.differences.length}><Icon name={match?.differences.length ? 'flag' : 'check'} size={14} /></span><span class="line">{line}</span>{/snippet}

{#snippet checked(title = true)}
  {#if match?.how?.length}
    {#if title}<h4>How this was checked</h4>{/if}
    <dl>
      {#each match.how as h (h.what)}
        <div><dt>{h.what}</dt><dd>{h.how[0].toUpperCase() + h.how.slice(1)}</dd></div>
      {/each}
    </dl>
  {/if}
{/snippet}

{#snippet unsure()}
  {#if match?.unsure?.length}
    <h4>Could not tell</h4>
    <ul>
      {#each match.unsure as u, i (i)}
        <li><b>Part {u.part}{u.title ? `, “${u.title}”` : ''}</b><span>{sentence(u.why)}</span></li>
      {/each}
    </ul>
  {/if}
{/snippet}

{#if match}
  <section class="match" aria-label="Storyboard" data-testid="storyboard-match">
    {#if match.differences.length}
      <details open={wrong}>
        <summary>{@render head()}<span class="more">{match.differences.length === 1 ? 'See the difference' : `See ${match.differences.length} differences`}</span></summary>
        <ul>
          {#each match.differences as d, i (i)}
            <li><b>{#if d.state === 'fault'}<span class="wrong">Failed check</span> · {/if}{d.part ? `Part ${d.part}${d.title ? `, “${d.title}”` : ''}` : d.what}</b><span>{sentence(d.why || 'No reason was given')}</span></li>
          {/each}
        </ul>
        {@render unsure()}
        {#if onboard}<button class="btn sm" onclick={onboard}>Open the storyboard</button>{/if}
        {@render checked()}
      </details>
    {:else if match.how?.length || match.unsure?.length}
      <details>
        <summary>{@render head()}{#if match.unsure?.length}<span class="muted">{match.unsure.length} could not be told</span>{/if}<span class="more">How this was checked</span></summary>
        {@render unsure()}
        {@render checked(!!match.unsure?.length)}
      </details>
    {:else}<p>{@render head()}</p>{/if}
    {#if match.plugins?.length}
      <details>
        <summary class="plugin-summary"><span class="mark some"><Icon name="image" size={14} /></span><span class="more">Plugins in the finished video</span></summary>
        <ul class="plugins">
          {#each match.plugins as result, i (i)}
            <li>
              {#if result.part}<b>Part {result.part}{result.title ? `, “${result.title}”` : ''}</b>{/if}
              <PluginResult {result} />
            </li>
          {/each}
        </ul>
      </details>
    {/if}
    {#if without.length}
      <details data-testid="left-out">
        <summary><span class="mark some"><Icon name="image" size={14} /></span><span class="line">{without.length === 1 ? '1 picture of your taste is not in the storyboard you approved' : `${without.length} pictures of your taste are not in the storyboard you approved`}</span><span class="more">{without.length === 1 ? 'See it' : 'See them'}</span></summary>
        <ul>
          {#each without as x, i (i)}
            <li><b>{fileName(x.file)}</b><span>{x.part ? `Part ${x.part}${x.title ? `, “${x.title}”` : ''}` : ''}{x.word ? `, when “${x.word}” is said` : ''}.</span></li>
          {/each}
        </ul>
        {#if onboard}<button class="btn sm" onclick={onboard}>Add them in the storyboard</button>{/if}
      </details>
    {/if}
  </section>
{/if}

<style>
  .match { flex: none; margin: var(--s-3) var(--s-4) 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  summary, p { display: flex; align-items: center; gap: var(--s-2); margin: 0; min-height: 28px; }
  summary { cursor: pointer; list-style: none; }
  summary::-webkit-details-marker { display: none; }
  .mark { display: inline-flex; color: var(--c-success); }
  .some { color: var(--c-muted); }
  .wrong { color: var(--c-danger); }
  .line { color: var(--c-text); }
  .more { text-decoration: underline; text-underline-offset: 2px; }
  ul { list-style: none; display: grid; gap: var(--s-2); max-width: 80ch; margin: var(--s-2) 0 var(--s-3); padding: 0; }
  h4 { margin: var(--s-4) 0 var(--s-1); color: var(--c-text); font-size: inherit; font-weight: var(--fw-md); }
  dl { display: grid; gap: var(--s-1); margin: var(--s-1) 0 var(--s-3); }
  dl div { display: grid; grid-template-columns: 20ch 1fr; gap: var(--s-3); }
  dt { color: var(--c-text); }
  dd { margin: 0; }
  @media (max-width: 640px) { dl div { grid-template-columns: 1fr; gap: 0; } dl { gap: var(--s-2); } }
  li { display: grid; gap: 2px; }
  .plugin-summary .more { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .plugins { gap: var(--s-4); max-height: 32dvh; overflow: auto; }
  li b { color: var(--c-text); font-weight: var(--fw-md); }
</style>
