// A button that can do nothing while Rushes is not there: it rests until the connection is back, and keeps its place and
// the focus. The page says once why (RunLine, or the line at the foot). Use: `<button use:needsServer>`.
import { app } from './app.svelte';

const stop = (e: Event) => { e.preventDefault(); e.stopImmediatePropagation(); };

export function needsServer(node: HTMLElement): void {
  $effect(() => {
    if (!app.away) return;
    const had = node.getAttribute('aria-disabled');
    node.setAttribute('aria-disabled', 'true');
    node.addEventListener('click', stop, true);
    return () => {
      if (had === null) node.removeAttribute('aria-disabled');
      else node.setAttribute('aria-disabled', had);
      node.removeEventListener('click', stop, true);
    };
  });
}
