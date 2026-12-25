<script lang="ts">
  // Settings, Updates: how it stands, the switch, and what to put in a bug report.
  import { app } from '../lib/app.svelte';
  import { howFar } from '../lib/noticeModel';
  import { aboutRows, aboutText, type UpdateAct } from '../lib/updateModel';
  import { updates } from '../lib/updates.svelte';
  import Icon from './Icon.svelte';

  const s = $derived(updates.standing);
  const v = $derived(updates.here);
  const far = $derived(s.progress ? howFar(s.progress) : null);
  const icon = $derived(s.tone === 'ok' ? 'check' : s.tone === 'bad' ? 'warn' : s.tone === 'news' ? 'download' : null);
  const checking = $derived(updates.checking || updates.told?.phase === 'checking');
  function act(id: UpdateAct) {
    void updates[id]();
  }
  async function copy(text: string, said: string) {
    try { await navigator.clipboard.writeText(text); app.toast('ok', said); } catch { app.toast('error', 'The browser did not allow copying.', 'Select the text and copy it yourself.'); }
  }
</script>

<div class="state {s.tone}" role="status">
  {#if icon}<span class="mark"><Icon name={icon} size={16} /></span>{/if}
  <div class="what">
    <p class="title">{s.title}</p>
    {#if s.text}<p class="dim">{s.text}</p>{/if}
    {#if s.progress}
      <div class="bar" class:unknown={far === null} role="progressbar" aria-label={s.title} aria-valuemin={0} aria-valuemax={100} aria-valuenow={far === null ? undefined : Math.round(far * 100)}><i style="transform:scaleX({far ?? 1})"></i></div>
      {#if s.progress.text}<p class="dim num" aria-live="off">{s.progress.text}</p>{/if}
    {/if}
    {#if s.command}
      <div class="command"><code>{s.command}</code><button class="btn sm" onclick={() => copy(s.command!, 'Copied the command.')}>Copy</button></div>
    {/if}
    {#if s.link}<a class="link" href={s.link.href} target="_blank" rel="noopener noreferrer">{s.link.label}<Icon name="external" size={12} /></a>{/if}
  </div>
  {#if s.act}<button class="btn" class:primary={s.act.main} disabled={checking} onclick={() => act(s.act!.id)}>{s.act.label}</button>{/if}
  {#if s.other}<button class="btn ghost" disabled={checking} onclick={() => act(s.other!.id)}>{s.other.label}</button>{/if}
</div>

{#if v}
  <div class="set-rows airy">
    {#if updates.able}
      <div class="set-row">
        <div class="set-what"><span id="st-auto">Look for updates automatically</span><small id="st-auto-what">{updates.byApp ? 'Rushes asks GitHub every six hours and downloads quietly. It never interrupts an edit.' : 'Rushes asks GitHub once a day while it is open. It only tells you.'}</small></div>
        <button class="switch" role="switch" aria-labelledby="st-auto" aria-describedby="st-auto-what" aria-checked={updates.auto} onclick={() => updates.setAuto(!updates.auto)}></button>
      </div>
    {/if}
    <div class="set-row">
      <div class="set-what"><span>Release notes</span><small>What this version changed. Opens in the browser.</small></div>
      <a class="btn" href={v.notes} target="_blank" rel="noopener noreferrer">Read the notes<Icon name="external" size={14} /></a>
    </div>
  </div>
  <section aria-labelledby="st-about">
    <h3 id="st-about">About this installation</h3>
    <div class="about">
      <dl>{#each aboutRows(v, updates.told) as r (r.name)}<div><dt>{r.name}</dt><dd class="num">{r.value}</dd></div>{/each}</dl>
      <button class="btn" aria-label="Copy the versions for a bug report" onclick={() => copy(aboutText(v, updates.told), 'Copied. Paste it into your bug report.')}>Copy</button>
    </div>
  </section>
{/if}

<style>
  .state { display: flex; flex-wrap: wrap; align-items: flex-start; gap: var(--s-5); min-height: var(--h-touch); margin-bottom: var(--s-6); padding: var(--s-6); border-radius: var(--r-md); background: var(--c-raised); }
  .mark { display: grid; margin-top: 2px; color: var(--c-muted); }
  .ok .mark { color: var(--c-success); }
  .bad .mark { color: var(--c-danger); }
  .what { flex: 1 1 220px; min-width: 0; overflow-wrap: anywhere; }
  .title { font-weight: 600; text-wrap: balance; }
  .dim { margin-top: var(--s-1); color: var(--c-muted); text-wrap: pretty; }
  .num { font-variant-numeric: tabular-nums; }
  .bar { height: 4px; margin-top: var(--s-4); border-radius: var(--r-xs); background: var(--c-line); overflow: hidden; }
  .bar i { display: block; height: 100%; background: var(--c-text); transform-origin: left; transition: transform var(--m-progress) linear; }
  .bar.unknown i { opacity: 0.35; }
  .command { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); margin-top: var(--s-4); }
  .command code { min-width: 0; padding: var(--s-2) var(--s-4); border-radius: var(--r-xs); background: var(--c-surface); user-select: all; overflow-wrap: anywhere; }
  .link { display: inline-flex; align-items: center; min-height: 24px; gap: var(--s-2); margin-top: var(--s-3); color: var(--c-text); font-size: var(--fs-sm); text-underline-offset: 3px; }
  section { margin-top: var(--s-8); }
  h3 { margin-bottom: var(--s-4); }
  .about { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: var(--s-5); }
  dl { flex: 1 1 220px; margin: 0; }
  dl div { display: flex; gap: var(--s-5); padding: var(--s-2) 0; }
  dt { flex: none; width: 96px; color: var(--c-muted); }
  dd { margin: 0; min-width: 0; overflow-wrap: anywhere; user-select: text; }
  @media (max-width: 600px) {
    .state .btn, .about .btn, .link { min-height: var(--h-touch); }
    .state > .btn { flex: 1 1 100%; }
  }
</style>
