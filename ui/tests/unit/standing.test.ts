// The page's side of tests/data/standing.json: what Home, the sidebar and the run switcher say of a project after what
// happened to it. tests/test_done_or_ready.py lets it really happen and checks that the server sends these rows.
import { describe, expect, it } from 'vitest';
import table from '../../../tests/data/standing.json';
import { projectState } from '../../src/lib/home';
import { runDot, runStatusText, viewOf, type RunRow } from '../../src/lib/runs';

const DOTS: Record<string, string> = { Done: 'done', 'Storyboard approved': 'ask', 'Waiting for your storyboard': 'ask', '1 check failed': 'warning', Running: 'live', 'Waiting for you': 'ask', 'All signed': 'ask', Stopped: 'warning' };
const VIEWS: Record<string, string> = { Open: 'review', 'Open storyboard': 'storyboard', 'Make the video': 'run', 'See the checks': 'run', 'Watch progress': 'run', Review: 'review', Resume: 'run' };

describe('how a project stands after what happened to it', () => {
  it.each(table.rows.map((r) => [r.after.join(' > ') || 'finished', r] as const))('%s', (_, r) => {
    const run = { profile: 'talking-head', outdir: '', draft: false, running: null, master: true, storyboard: true, ...r.list } as RunRow;
    const [label, action] = r.home;
    const home = projectState(1, run);
    expect([home.label, home.action.label]).toEqual([label, action]);
    expect(runStatusText(run)).toBe(label === 'Done' ? 'Finished' : label);
    expect(runDot(run)).toBe(DOTS[label]);
    expect(viewOf(run)).toBe(VIEWS[action]);
  });
});
