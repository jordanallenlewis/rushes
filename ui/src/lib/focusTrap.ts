/** The open dialogs, the one on top last. */
const open: HTMLElement[] = [];

/** A dialog's keys: Escape closes, Tab stays inside, and no key reaches the screen under it. Focus goes back when it closes. */
export function focusTrap(node: HTMLElement, onclose: () => void): { destroy: () => void } {
  const opener = document.activeElement as HTMLElement | null;
  const keys = (e: KeyboardEvent) => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onclose(); return; }
    if (e.key === 'Tab') {
      const items = [...node.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select, textarea, [href]')];
      const at = items.indexOf(document.activeElement as HTMLElement);
      items[e.shiftKey ? (at <= 0 ? items.length - 1 : at - 1) : at === items.length - 1 ? 0 : at + 1]?.focus();
      e.preventDefault();
      return;
    }
    if (!e.ctrlKey && !e.metaKey) e.stopPropagation();
  };
  // A button that is disabled while it works loses the focus to the page itself: the keys are still this dialog's.
  const stray = (e: KeyboardEvent) => { if (e.target === document.body && open.at(-1) === node) keys(e); };
  open.push(node);
  node.addEventListener('keydown', keys);
  document.addEventListener('keydown', stray, true);
  (node.querySelector<HTMLElement>('[data-first]') ?? node.querySelector<HTMLElement>('input, button'))?.focus();
  return { destroy: () => { open.splice(open.indexOf(node), 1); node.removeEventListener('keydown', keys); document.removeEventListener('keydown', stray, true); requestAnimationFrame(() => opener?.isConnected && opener.focus()); } };
}
