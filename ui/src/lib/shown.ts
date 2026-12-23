// The studio tells the engine that it drew. The desktop app asks the engine for it: a window whose page loaded but
// stayed empty (a refused script) must not count as an open studio. In a browser nobody asks.
interface Posts { post(path: string, body: unknown): Promise<unknown> }

const TRIES = 30;

/** Say it until the engine heard it; one that is busy with its first start can miss it. True when it was said. */
export async function sayShown(client: Posts, root: Element | null = document.getElementById('app'), pause = 1000): Promise<boolean> {
  if (!root?.childElementCount) return false;
  for (let n = 0; n < TRIES; n++) {
    try { await client.post('api/studio/shown', {}); return true; } catch { await new Promise((done) => setTimeout(done, pause)); }
  }
  return false;
}
