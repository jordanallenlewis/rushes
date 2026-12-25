/** The open dialogs, the one on top last. */
const open: HTMLElement[] = [];

const CANDIDATES = 'a[href], button, input, select, textarea, summary, video[controls], audio[controls], [contenteditable="true"], [tabindex]';

/** What Tab stops at inside `node`, in the page's order. Of a group of radio buttons that is the chosen one, as in the browser. */
export function tabStops(node: HTMLElement): HTMLElement[] {
  const all = [...node.querySelectorAll<HTMLElement>(CANDIDATES)].filter((el) => {
    if (el.tabIndex < 0 || el.matches(':disabled') || el.closest('[inert], [hidden]')) return false;
    const shut = el.closest('details:not([open])');
    if (shut && !(el.matches('summary') && el.parentElement === shut && !shut.parentElement?.closest('details:not([open])'))) return false;
    return typeof el.checkVisibility !== 'function' || el.checkVisibility({ visibilityProperty: true });
  });
  return all.filter((el) => {
    if (!(el instanceof HTMLInputElement) || el.type !== 'radio' || !el.name) return true;
    const group = all.filter((x): x is HTMLInputElement => x instanceof HTMLInputElement && x.type === 'radio' && x.name === el.name && x.form === el.form);
    return el === (group.find((x) => x.checked) ?? group[0]);
  });
}

/** Tab inside a dialog: to the next stop, from the last one to the first, and back. Call it for every key; it answers Tab only. */
export function tabInside(node: HTMLElement, e: KeyboardEvent): void {
  if (e.key !== 'Tab' || e.ctrlKey || e.altKey || e.metaKey) return;
  e.preventDefault();
  const stops = tabStops(node);
  const here = document.activeElement;
  const at = stops.indexOf(here as HTMLElement);
  if (at >= 0) { stops[(at + (e.shiftKey ? -1 : 1) + stops.length) % stops.length].focus(); return; }
  // from something that is no stop itself, such as a heading that was given the focus: on from its place in the page
  const inside = here !== node && node.contains(here);
  const is = (el: HTMLElement, where: number) => inside && !!(here!.compareDocumentPosition(el) & where);
  const next = e.shiftKey ? stops.filter((el) => is(el, Node.DOCUMENT_POSITION_PRECEDING)).at(-1) ?? stops.at(-1) : stops.find((el) => is(el, Node.DOCUMENT_POSITION_FOLLOWING)) ?? stops[0];
  next?.focus();
}

const typed = (e: KeyboardEvent) => (e.target as Element | null)?.matches?.('input, textarea, select') ?? false;

/** A dialog's keys: Escape closes, Tab stays inside, and no key reaches the screen under it. Focus goes back when it closes. */
export function focusTrap(node: HTMLElement, onclose: () => void): { destroy: () => void } {
  const opener = document.activeElement as HTMLElement | null;
  const keys = (e: KeyboardEvent) => {
    // `data-closes`: the key that opened it closes it as well
    if (e.key === 'Escape' || (e.key === node.dataset.closes && !typed(e))) { e.preventDefault(); e.stopPropagation(); onclose(); return; }
    if (e.key === 'Tab') { tabInside(node, e); return; }
    if (!e.ctrlKey && !e.metaKey) e.stopPropagation();
  };
  // A button that is disabled while it works loses the focus to the page itself: the keys are still this dialog's.
  const stray = (e: KeyboardEvent) => { if (e.target === document.body && open.at(-1) === node) keys(e); };
  let over = true;
  const start = () => {
    if (!over) return;
    over = false;
    open.push(node);
    node.addEventListener('keydown', keys);
    document.addEventListener('keydown', stray, true);
    (node.matches('[data-first]') ? node : node.querySelector<HTMLElement>('[data-first]') ?? node.querySelector<HTMLElement>('input, button'))?.focus();
  };
  // A dialog that fades out is over when it starts to: the next key is the page's again, not swallowed by what is left of it.
  const end = () => {
    if (over) return;
    over = true;
    open.splice(open.indexOf(node), 1);
    node.removeEventListener('keydown', keys);
    document.removeEventListener('keydown', stray, true);
  };
  // What still has the focus in here lets go of it; what has it elsewhere by now keeps it.
  const back = () => { if (node.contains(document.activeElement)) (document.activeElement as HTMLElement).blur(); giveBack(opener); };
  // (told late it may be open again by then: Svelte makes only what goes away inert)
  const fade = () => { if (node.inert === false) return; end(); back(); };
  node.addEventListener('outrostart', fade);
  node.addEventListener('introstart', start); // opened again before it was gone: it is the same element, and traps again
  start();
  return { destroy: () => { node.removeEventListener('outrostart', fade); node.removeEventListener('introstart', start); if (over) return; end(); requestAnimationFrame(back); } };
}
/**
 * Where the focus was before a dialog; when that is gone, or was nowhere, the page itself. A focus that is somewhere by
 * then stays: what the dialog led to (another dialog, a field) has it.
 */
export function giveBack(opener: HTMLElement | null): void {
  if (!focusIsNowhere()) return;
  if (opener?.isConnected && opener !== document.body) opener.focus();
  else focusPage();
}

/**
 * A popover that is not a dialog over everything closes when Tab leaves it: open, it would cover what has the focus
 * next. `node` holds the popover and the button that opens it.
 */
export function closeOnLeave(node: HTMLElement, close: () => void): { update: (close: () => void) => void; destroy: () => void } {
  let tab = false;
  const press = () => { tab = false; };
  const key = (e: KeyboardEvent) => { tab = e.key === 'Tab'; };
  // past the last stop of the page the focus goes nowhere at first: that is leaving as well
  const away = (e: FocusEvent) => { if (tab && !node.contains(e.relatedTarget as Node | null)) close(); };
  document.addEventListener('keydown', key, true);
  document.addEventListener('pointerdown', press, true);
  node.addEventListener('focusout', away);
  return { update: (next) => { close = next; }, destroy: () => { document.removeEventListener('keydown', key, true); document.removeEventListener('pointerdown', press, true); node.removeEventListener('focusout', away); } };
}

/** The page itself has the focus, or nothing has: nobody is anywhere on purpose. */
export function focusIsNowhere(): boolean {
  const here = document.activeElement;
  return !here || here === document.body || here.matches('main');
}
/** The focus goes to the open page, so that Tab goes on from its first control. */
export function focusPage(): void {
  const page = document.querySelector<HTMLElement>('main');
  if (!page) return;
  if (!page.hasAttribute('tabindex')) page.tabIndex = -1;
  page.focus({ preventScroll: true });
}

/**
 * A button that is disabled while its work goes on loses the focus. Call this before, and what it returns after: the focus
 * is on the button again, or on `or` when it has gone. A focus that is somewhere else by then stays there.
 */
export function holdFocus(or?: () => HTMLElement | null | undefined): () => void {
  const had = document.activeElement as HTMLElement | null;
  return () => {
    if (!had || had === document.body || (document.activeElement !== had && !focusIsNowhere())) return;
    if (had.isConnected && !had.matches(':disabled')) had.focus(); else or?.()?.focus();
  };
}
