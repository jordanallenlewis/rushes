/** Says on a row that scrolls sideways where there is more of it: the classes `more-left` and `more-right`, for a fade or an
 * arrow at that edge. `onchange` hears of every change. */
export function scrollHint(node: HTMLElement, onchange?: (at: { left: boolean; right: boolean }) => void) {
  let said = '';
  const look = () => {
    const at = { left: node.scrollLeft > 2, right: node.scrollLeft + node.clientWidth < node.scrollWidth - 2 };
    node.classList.toggle('more-left', at.left); node.classList.toggle('more-right', at.right);
    const now = `${at.left} ${at.right}`; if (now !== said) { said = now; onchange?.(at); }
  };
  node.addEventListener('scroll', look, { passive: true });
  const seen = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(look);
  seen?.observe(node); for (const c of node.children) seen?.observe(c);
  look();
  return { destroy() { node.removeEventListener('scroll', look); seen?.disconnect(); } };
}
