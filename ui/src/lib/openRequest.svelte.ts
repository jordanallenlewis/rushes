// One click from a result card (#42) to the thing it names: an output opened in the Outputs preview, or a decision
// picked on Review. The card sets the request and goes to the view; the view takes it once its list has the item.
class OpenRequest {
  output = $state<string | null>(null);
  decision = $state<string | null>(null);
  /** The checks of the finished video, opened in Outputs. */
  checks = $state(false);
  /** Why the run failed, opened on the Run page. */
  why = $state(false);

  /** The request of `kind`, cleared: the view acts on it once. */
  take(kind: 'output' | 'decision'): string | null {
    const v = this[kind];
    this[kind] = null;
    return v;
  }
}

export const openRequest = new OpenRequest();

/** The Outputs row that shows `path` and which of its files: thumbnails share one row. */
export function outputTarget(path: string, rows: { id: string; files: { path: string }[] }[]): { id: string; sub: number } | null {
  for (const row of rows) {
    const sub = row.files.findIndex((f) => f.path === path);
    if (row.id === path || sub >= 0) return { id: row.id, sub: Math.max(0, sub) };
  }
  return null;
}
