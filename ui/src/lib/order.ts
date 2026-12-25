// What stands above what depends on the width of the window. CSS changes that for the eye only: Tab and a screen reader go
// by the order of the page, so the page itself changes. The element is moved, not drawn again: it keeps what is open in
// it, how far it has scrolled and the focus.

type Moves = ParentNode & { moveBefore?: (node: Node, before: Node | null) => void };

/** Puts `node` into `parent` before `before` (null: at the end). Nothing happens when it stands there already. */
export function place(node: HTMLElement, parent: HTMLElement, before: Element | null): void {
  if (node.parentElement === parent && node.nextElementSibling === before) return;
  const focus = node.contains(document.activeElement) ? (document.activeElement as HTMLElement) : null;
  const scrolled = [node, ...node.querySelectorAll<HTMLElement>('*')].filter((el) => el.scrollTop || el.scrollLeft).map((el) => [el, el.scrollLeft, el.scrollTop] as const);
  const to = parent as Moves;
  if (to.moveBefore) to.moveBefore(node, before);
  else parent.insertBefore(node, before);
  for (const [el, x, y] of scrolled) { el.scrollLeft = x; el.scrollTop = y; }
  if (focus && focus !== document.activeElement) focus.focus({ preventScroll: true });
}
