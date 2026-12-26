// The keyboard focus is never lost. A browser puts it on the page itself (`body`) when the element that has it is taken
// away or disabled: a deleted row, a dialog that closes, a button that has become another one. Somebody with a keyboard or a screen
// reader then starts again at the top of the page.
//
// Invariants
// - What takes the focus on purpose wins: this acts a moment later, and only when nothing has it. Test:
//   focus-keep.test.ts "leaves the focus where somebody put it".
// - A closed dialog gives it back to what opened it; a removed row to the same control of the next row; anything else to
//   the main part of the page. It never lands on another action by guess. Test: focus-keep.test.ts.
// - A press on an empty part of the page is no loss. Test: focus-keep.test.ts "a press beside everything".

const CONTROLS = 'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex="0"]';
const DIALOG = '[role="dialog"], [role="alertdialog"]';
const ROW = 'li, article, tr, [role="row"], [role="option"]';
/** Long enough for a dialog that gives the focus back by itself (one frame). */
const WAIT_MS = 40;

/** The main part of the page that is open: what follows its toolbar. */
export function mainPart(doc: Document = document): HTMLElement | null {
  const content = doc.getElementById('content');
  return content?.querySelector<HTMLElement>('main') ?? content?.querySelector<HTMLElement>('.body > .view') ?? content;
}
export function focusHome(doc: Document = document): void {
  const main = mainPart(doc);
  if (!main) return;
  if (!main.hasAttribute('tabindex')) main.tabIndex = -1;
  main.dataset.home = ''; // no ring around the whole page (app.css)
  main.focus({ preventScroll: true });
}

const there = (el: HTMLElement | null | undefined): el is HTMLElement => !!el?.isConnected && (el.checkVisibility?.() ?? true) && !el.matches(':disabled');
/** What opened a menu stands for its items: they are gone as soon as one is chosen. */
const standsFor = (el: HTMLElement): HTMLElement => el.closest('[role="menu"]')?.parentElement?.querySelector<HTMLElement>('[aria-haspopup="menu"]') ?? el;
/** Where the focus is, with what comes next in case all of it is taken away. */
interface Place { el: HTMLElement; row: Element | null; which: number; rows: Element[] }
function placeOf(at: HTMLElement): Place {
  const el = standsFor(at);
  const row = el.closest(ROW);
  if (!row?.parentElement) return { el, row: null, which: -1, rows: [] };
  const all = [...row.parentElement.children].filter((x) => x.matches(ROW));
  const i = all.indexOf(row);
  return { el, row, which: [...row.querySelectorAll(CONTROLS)].indexOf(el), rows: [...all.slice(i + 1), ...all.slice(0, i).reverse()] };
}
/** Go there, or to the same control of the next row when the row is gone. */
function goTo(p: Place): boolean {
  if (there(p.el)) { p.el.focus(); return true; }
  if (!p.row || p.row.isConnected) return false; // the row is still there without its button: no other one is picked for it
  const all = [...(p.rows.find((r) => r.isConnected)?.querySelectorAll<HTMLElement>(CONTROLS) ?? [])];
  const same = all[Math.min(Math.max(p.which, 0), all.length - 1)];
  if (!there(same)) return false;
  same.focus();
  return true;
}

/** Watch the page; call it once. */
export function keepFocus(doc: Document = document): () => void {
  let last: { el: HTMLElement; place: Place } | null = null;
  const openers = new WeakMap<Element, Place | null>();
  const lost = () => !doc.activeElement || doc.activeElement === doc.body;

  const into = (e: FocusEvent) => {
    const el = e.target;
    if (!(el instanceof HTMLElement)) return;
    const dialog = el.closest(DIALOG);
    if (dialog && !openers.has(dialog)) openers.set(dialog, last && !dialog.contains(last.el) ? last.place : null);
    last = { el, place: placeOf(el) };
  };
  // left on purpose (a press beside everything): then nothing is lost. The field of the palette is left as it closes.
  const outOf = (e: FocusEvent) => {
    const el = e.target;
    if (e.relatedTarget || !(el instanceof HTMLElement) || el.closest(DIALOG)) return;
    setTimeout(() => { if (last?.el === el && el.isConnected && lost()) last = null; });
  };

  const seen = new MutationObserver((records) => {
    if (!last || !lost()) return;
    const { el, place } = last;
    for (const r of records) {
      const gone = [...r.removedNodes].find((node) => node instanceof HTMLElement && node.contains(el)) as HTMLElement | undefined;
      if (!gone && !(r.type === 'attributes' && r.target.contains(el) && el.matches(':disabled'))) continue;
      last = null;
      const dialog = gone && [...(gone.matches(DIALOG) ? [gone] : []), ...gone.querySelectorAll(DIALOG)].find((d) => d.contains(el));
      const opener = dialog && openers.get(dialog);
      setTimeout(() => {
        if (!lost()) return;
        if (there(el)) el.focus(); // it was only moved
        else if (!goTo(opener ?? place)) focusHome(doc);
      }, WAIT_MS);
      return;
    }
  });

  doc.addEventListener('focusin', into);
  doc.addEventListener('focusout', outOf);
  seen.observe(doc.body, { childList: true, subtree: true, attributeFilter: ['disabled'] });
  return () => { doc.removeEventListener('focusin', into); doc.removeEventListener('focusout', outOf); seen.disconnect(); };
}
