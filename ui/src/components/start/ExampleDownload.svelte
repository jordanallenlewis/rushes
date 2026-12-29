<script lang="ts">
  // The first page, the project list and setup all open the same example. Leaving the page stops it too.
  import { onDestroy } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { ofBytes } from '../../lib/noticeModel';

  let { busy = $bindable(false), leave = (show) => show() }: { busy: boolean; leave?: (show: () => void) => void | Promise<void> } = $props();
  let pending = $state<AbortController>();
  let progress = $state({ done: 0, total: 0 });

  export async function open() {
    if (busy) return;
    busy = true;
    progress = { done: 0, total: 0 };
    const request = new AbortController();
    pending = request;
    let timer: ReturnType<typeof setTimeout>;
    async function look() {
      if (pending !== request) return;
      try {
        const next = await app.client.exampleProgress();
        if (pending === request) progress = next;
      } catch { /* The request to open the project tells us how it ends. */ }
      if (pending === request) timer = setTimeout(look, 500);
    }
    timer = setTimeout(look, 300);
    try {
      const result = await app.client.example(request.signal);
      if (request.signal.aborted || 'cancelled' in result) return;
      await leave(() => {
        if (request.signal.aborted) return;
        app.go({ view: 'new', take: result.take });
        if (result.fallback) app.toast('info', 'Rushes couldn’t download the interview, so it opened the built-in example.');
      });
    } catch (e) {
      if (!request.signal.aborted) app.error(e, 'Could not open the example');
    } finally {
      clearTimeout(timer);
      if (pending === request) { pending = undefined; busy = false; }
    }
  }
  async function cancel() {
    if (!pending) return;
    pending.abort();
    pending = undefined;
    try { await app.client.cancelExample(); } catch (e) { app.error(e, 'Could not stop the download'); }
    finally { busy = false; }
  }
  onDestroy(() => void cancel());
</script>

{#if pending}
  <div class="example">
    <span role="status">Rushes is downloading the interview.</span>
    <progress aria-label="Example interview" max={progress.total || 1} value={progress.total ? progress.done : undefined}></progress>
    <span class="num">{ofBytes(progress.done, progress.total)}</span>
    <button class="btn sm" onclick={cancel}>Cancel download</button>
  </div>
{/if}

<style>
  .example { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: var(--s-4); padding: var(--s-4); }
  progress { accent-color: var(--c-text); }
</style>
