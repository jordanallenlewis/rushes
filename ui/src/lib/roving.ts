// A row of tabs, a group of round choices or a list to pick from is one stop for Tab, and the arrow keys move inside it
// (the pattern screen readers announce for these roles). `use:roving` on the element with the role does both.

const ITEMS = '[role="tab"], [role="radio"], [role="option"], [data-rove]';
const chosen = (el: HTMLElement) => el.getAttribute('aria-selected') === 'true' || el.getAttribute('aria-checked') === 'true';

/** Where an arrow key, Home or End leads from item `at` of `count`, or null for any other key. */
export function step(key: string, at: number, count: number): number | null {
  if (!count) return null;
  if (key === 'ArrowRight' || key === 'ArrowDown') return (at + 1) % count;
  if (key === 'ArrowLeft' || key === 'ArrowUp') return (Math.max(at, 0) - 1 + count) % count;
  if (key === 'Home') return 0;
  return key === 'End' ? count - 1 : null;
}

/**
 * `press`: an arrow also chooses what it reaches, as in a group of radio buttons. Without it the arrows only move the
 * focus and Enter or Space chooses: for tabs that open another page, and for a list of runs.
 */
export function roving(node: HTMLElement, press = false): { update: (press: boolean) => void; destroy: () => void } {
  const items = () => [...node.querySelectorAll<HTMLElement>(ITEMS)].filter((el) => !el.matches(':disabled') && (el.hasAttribute('data-rove') ? el.parentElement! : el).closest('[role="tablist"], [role="radiogroup"], [role="listbox"], [role="group"]') === node);
  const sync = () => {
    const all = items();
    const stop = all.find((el) => el === document.activeElement) ?? all.find(chosen) ?? all[0];
    for (const el of all) { const to = el === stop ? 0 : -1; if (el.tabIndex !== to || !el.hasAttribute('tabindex')) el.tabIndex = to; }
  };
  const key = (e: KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
    // a row of tabs lies on its side: up and down are the page's; after a click on a tab, or on a part of a picture, so are the others (theme.svelte.ts)
    const role = node.getAttribute('role');
    if (role === 'tablist' && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) return;
    if ((role === 'tablist' || role === 'group') && document.documentElement.dataset.focus === 'pointer') return;
    const all = items();
    const at = all.indexOf(document.activeElement as HTMLElement);
    const to = at < 0 ? null : step(e.key, at, all.length);
    if (to === null) return;
    e.preventDefault();
    e.stopPropagation(); // the arrows are this group's, not the timeline's
    all[to].focus();
    if (press) all[to].click();
  };
  const away = () => requestAnimationFrame(sync);
  const watch = new MutationObserver(sync);
  watch.observe(node, { childList: true, subtree: true, attributes: true, attributeFilter: ['aria-selected', 'aria-checked', 'disabled'] });
  node.addEventListener('keydown', key);
  node.addEventListener('focusin', sync);
  node.addEventListener('focusout', away);
  sync();
  return {
    update: (next) => { press = next; },
    destroy: () => { watch.disconnect(); node.removeEventListener('keydown', key); node.removeEventListener('focusin', sync); node.removeEventListener('focusout', away); },
  };
}
