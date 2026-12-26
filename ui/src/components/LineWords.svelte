<script lang="ts">
  // The words of one line of the script (#904), to say something else: the line is spoken again, the others stay.
  import Icon from './Icon.svelte';
  import { app } from '../lib/app.svelte';
  import type { IdeaSession } from '../lib/ideaSession.svelte';
  import type { ScriptLine } from '../lib/types';

  let { idea, line, title = 'Says' }: { idea: IdeaSession; line: ScriptLine; title?: string } = $props();
  const uid = $props.id();
  const draft = $derived(idea.drafts[line.n] ?? {});
  const words = $derived(draft.say ?? line.say);
  const source = $derived(draft.source ?? line.source ?? '');
  const flat = (text: string) => text.replace(/\s+/g, ' ').trim();
  const changed = $derived(flat(words) !== line.say || flat(source) !== (line.source ?? ''));
  /** A number or a name the idea does not hold: only the person knows where it comes from. */
  const asks = $derived(draft.source !== undefined || !!line.source || line.problems.some((p) => p.includes('(source)')));
  const sentence = (p: string) => (p[0].toUpperCase() + p.slice(1)).replace(' (source)', '').replace(/[^.!?]$/, '$&.');
  const type = (what: { say?: string; source?: string }) => { idea.drafts[line.n] = { ...draft, ...what }; };

  async function send() {
    if (!changed || !flat(words) || idea.waits) return;
    try { await idea.say(line, flat(words), flat(source)); } catch (e) { app.error(e, 'The words were not changed'); }
  }
</script>

<div class="line">
  <dt><label for="{uid}-say">{title}</label></dt>
  <dd>
    {#if line.record}<p>{line.say}</p><p class="muted">Your own recording plays here.</p>
    {:else}
      <textarea class="input" id="{uid}-say" rows="2" maxlength="400" value={words} aria-invalid={line.problems.length > 0} aria-describedby={line.problems.length ? `${uid}-wrong` : undefined} oninput={(e) => type({ say: e.currentTarget.value })}></textarea>
    {/if}
    {#if line.problems.length}<ul id="{uid}-wrong">{#each line.problems as p (p)}<li><Icon name="warn" size={14} /><span>{sentence(p)}</span></li>{/each}</ul>{/if}
    {#if !line.record}
      {#if asks}<label class="from" for="{uid}-source">Where it comes from</label><input class="input" id="{uid}-source" maxlength="300" value={source} oninput={(e) => type({ source: e.currentTarget.value })} />{/if}
      <button class="btn" disabled={!changed || !flat(words) || idea.waits} onclick={send}>Say this instead</button>
    {/if}
  </dd>
</div>

<style>
  dt { margin-bottom: var(--s-1); color: var(--c-faint); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  dd { display: flex; flex-direction: column; gap: var(--s-3); margin: 0; }
  p { font-size: var(--fs-lg); line-height: var(--lh-xl); }
  p.muted { font-size: var(--fs-md); line-height: var(--lh-md); }
  textarea { display: block; width: 100%; height: auto; padding: var(--s-3) var(--s-4); resize: none; field-sizing: content; font-size: var(--fs-lg); line-height: var(--lh-xl); }
  input { width: 100%; }
  .from { color: var(--c-muted); font-size: var(--fs-sm); }
  ul { display: flex; flex-direction: column; gap: var(--s-2); margin: 0; padding: 0; list-style: none; font-size: var(--fs-md); line-height: var(--lh-md); }
  li { display: flex; gap: var(--s-3); }
  li :global(svg) { flex: none; margin-top: var(--s-1); color: var(--c-warning); }
  .btn { align-self: flex-start; }
</style>
