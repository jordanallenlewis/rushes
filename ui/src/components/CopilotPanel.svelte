<script lang="ts">
  import { onMount } from 'svelte';
  import { ApiError } from '../lib/api';
  import type { Decision } from '../lib/reviewModel';
  import { app } from '../lib/app.svelte';
  import { fmtTime } from '../lib/runModel';
  import type { CopilotItem, CopilotReport } from '../lib/types';

  const client = app.client; // of the device this project is on, also when the page has moved on meanwhile

  let { take, profile, seek, list = [], hasCopilot = $bindable(false), readOnly = false }: {
    take: string; profile: string; seek: (time: number) => void; list?: Decision[]; hasCopilot?: boolean; readOnly?: boolean;
  } = $props();
  let report = $state<CopilotReport>();
  let busy = $state(false);
  let message = $state('');
  let failed = $state(false);
  const groups = $derived(report ? [report.suggestions, ...report.rounds] : []);
  const items = $derived(groups.flat());
  const applied = $derived(items.filter(item => item.active).length);
  const labels: Record<string, string> = {
    cut: 'Remove passage', removed: 'Restore line', chapter: 'Remove chapter', graphic: 'Hide graphic',
    move: 'Remove camera move', cover: 'Remove cut cover', music: 'Remove music', ambience: 'Remove ambience', sfx: 'Mute sound',
    broll: 'Remove B-roll', card: 'Hide card', layout: 'Remove layout change', cold_open: 'Remove cold open',
  };

  onMount(async () => {
    try {
      const qa = await client.qa(take, profile);
      const data = qa.copilot as CopilotReport | undefined;
      hasCopilot = !!data;
      if (!data) return;
      // A recut replaces the first draft: its times no longer point at this video, so only its decisions stay.
      const earlier = data.rounds.slice(0, -1).flat().filter(item => item.decision).map(({ time: _, ...item }) => item);
      report = { ...data, suggestions: [...data.suggestions, ...earlier], rounds: data.rounds.slice(-1) };
      for (const item of items) {
        item.active ??= data.applied.some(row => row.id === item.decision?.id && row.rev === item.decision.rev);
      }
      failed = !!data.stopped || (qa.ai_jobs as {job: string; outcome: string}[] | undefined)?.some(
        a => ['copilot', 'critic'].includes(a.job) && a.outcome === 'failed') === true;
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 404)) app.error(error, 'Could not load the co-pilot report');
    }
  });

  async function change(item: CopilotItem) {
    if (!item.decision || busy || readOnly) return;
    busy = true;
    message = '';
    try {
      const action = item.active ? 'undo' : 'apply';
      const result = await client.applyFeedback(take, profile, { copilot: item.decision, action });
      if (!result.edits_changed) {
        message = result.conflicts[0]?.message ?? result.for_agent?.unmapped?.[0]?.reason ?? 'No change. Check the current edit and saved feedback.';
        return;
      }
      for (const other of items) {
        const d = other.decision;
        if (d?.id === item.decision.id && d.rev === item.decision.rev && d.text === item.decision.text) {
          other.active = action === 'apply';
        }
      }
      message = (item.active ? 'Applied.' : 'Undone.') + ' Run again with the co-pilot off to update the video.';
    } catch (error) {
      app.error(error, 'Could not change this edit');
    } finally {
      busy = false;
    }
  }
</script>

{#if report}
  <details class="copilot">
    <summary>Co-pilot · {report.level === 'advise' ? 'Advise' : 'Run it'} · {items.length} {items.length === 1 ? 'suggestion' : 'suggestions'} · {applied} applied{!report.brief?.topic ? ' · No brief returned' : failed ? ' · Some requests failed' : ''}</summary>
    {#if !report.brief?.topic || failed}<p>The service couldn’t finish every request. The regular run continued.</p>{/if}
    {#if report.brief?.topic}
      <strong>{report.brief.topic}</strong>
      <details>
        <summary>Edit brief</summary>
        {#each Object.entries(report.brief) as [key, value]}
          {#if key !== 'topic'}<p><b>{key[0].toUpperCase() + key.slice(1)}</b> {value}</p>{/if}
        {/each}
      </details>
    {/if}
    {#if message}<p role="status">{message}</p>{/if}
    {#if readOnly && items.some(item => item.decision)}<p class="muted">Editing requires a writable profile and saved feedback.</p>{/if}
    {#each groups as group, index}
      {#if index && group.length}<h3>Notes on this cut</h3>{/if}
      {#each group as item}
        {@const d = item.decision}
        {@const target = d && list.find(row => row.id === d.id && row.rev === d.rev)}
        <div class="item">
          {#if item.time != null}
            <button class="btn sm" onclick={() => seek(item.time!)}>{fmtTime(item.time, true)}</button>
          {/if}
          <div class="reason">
            {#if d}
              <b>{d.action === 'change' ? 'Correct caption' : labels[d.id.split(':')[0]] ?? 'Remove item'}</b>
              {#if d.text || item.text || target?.text} “{d.text ?? item.text ?? target?.text}”{/if}
              <small class="muted">{target ? `${fmtTime(target.t0, true)} · ` : ''}{item.active ? 'Applied' : 'Suggested'}</small>
            {:else}<b>{(item.kind ?? 'note').replace(/^./, c => c.toUpperCase())}</b>{/if}
            <p>{item.reason}</p>
          </div>
          {#if d}
            <button class="btn sm" disabled={readOnly} aria-disabled={busy || readOnly} onclick={() => change(item)}>{item.active ? 'Undo' : 'Apply'}</button>
          {/if}
        </div>
      {/each}
    {/each}
    {#each report.warnings ?? [] as warning}<p>{warning}</p>{/each}
    {#if report.calls != null}<small class="muted">{report.calls} {report.calls === 1 ? 'request' : 'requests'} · {Math.round(report.seconds ?? 0)} s</small>{/if}
  </details>
{/if}

<style>
  .copilot { overflow-wrap: anywhere; padding-block: var(--s-3); border-block: 1px solid var(--c-line); }
  summary { cursor: pointer; font-weight: 600; padding-block: var(--s-2); }
  .item { display: flex; gap: var(--s-3); align-items: baseline; padding-block: var(--s-3); border-top: 1px solid var(--c-line); }
  .reason { flex: 1; min-width: 0; }
  small { display: block; }
  p { margin: var(--s-2) 0; }
  .item { flex-wrap: wrap; }
  .reason { flex-basis: 100%; order: -1; }
</style>
