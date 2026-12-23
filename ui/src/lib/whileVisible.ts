/** `setInterval` for a list on screen: it rests while the page is hidden (a tab behind another one, the desktop app's
 * window put away) and runs at once when the page is seen again. Returns the function that ends it. */
export function whileVisible(run: () => void, every: number): () => void {
  const timer = setInterval(() => { if (!document.hidden) run(); }, every);
  const seen = () => { if (!document.hidden) run(); };
  document.addEventListener('visibilitychange', seen);
  return () => {
    clearInterval(timer);
    document.removeEventListener('visibilitychange', seen);
  };
}
