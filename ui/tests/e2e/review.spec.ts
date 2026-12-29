import { expect, test, type Page } from '@playwright/test';
import { THEMES } from '../../src/lib/tokens';
import { applyButton, detailX, direct, ownServer, submitChange, resetFeedback, rgb, seekOverview } from './util';

test.beforeEach(async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/review');
  await expect(page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').first()).toBeVisible();
});

test('keep, reject, undo and note at the playhead, then save', async ({ page }) => {
  const list = page.getByRole('region', { name: 'Decisions', exact: true });
  const first = list.locator('li.dec').first();
  await first.getByRole('button', { name: /^Keep/ }).click();
  await expect(first.getByRole('button', { name: /^Keep/ })).toHaveAttribute('aria-pressed', 'true');
  await expect(first).toHaveAttribute('data-state', 'kept');
  await expect(list).toContainText('1 kept');
  const second = list.locator('li.dec').nth(1);
  await second.getByRole('button', { name: /^Reject/ }).click();
  await expect(list).toContainText('1 rejected');
  // undo lives in the toolbar's "more" menu (and on Ctrl+Z and U)
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /^Undo/ }).click();
  await expect(list).toContainText('0 rejected');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Add note', exact: true }).click();
  await page.getByLabel('Note at the playhead').fill('Trim the breath here');
  await page.keyboard.press('Enter');
  await expect(page.getByText('Trim the breath here')).toBeVisible();
  await page.getByRole('button', { name: /^Save feedback/ }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Feedback saved' })).toBeVisible();
});

// #457: undoing the only pending change leaves nothing to save.
test('undoing the only pending change clears the unsaved mark on Save feedback', async ({ page }) => {
  const save = page.getByRole('button', { name: /^Save feedback/ });
  await expect(save).toHaveAccessibleName('Save feedback');
  await expect(save).toBeDisabled();
  const list = page.getByRole('region', { name: 'Decisions', exact: true });
  await list.locator('li.dec').nth(1).getByRole('button', { name: /^Reject/ }).click();
  await expect(list).toContainText('1 rejected');
  await expect(save).toHaveAccessibleName('Save feedback (unsaved)');
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: /^Undo/ }).click();
  await expect(list).toContainText('0 rejected');
  await expect(save).toHaveAccessibleName('Save feedback');
  await expect(save).toBeDisabled();
  await expect(save.locator('i.dirty')).toHaveCount(0);
});

// #456: the master keeps showing a rejected item until the re-render lands, so its box on the picture says so.
test('a rejected graphic is marked on the picture until the re-render, and undo clears the mark', async ({ page }) => {
  const LT = 'graphic:lower-third:4a7c19e2b0';
  const row = page.getByRole('region', { name: 'Decisions', exact: true }).locator(`li.dec[data-id="${LT}"]`);
  await row.locator('button.body').click(); // seeks into the lower third
  const box = page.locator(`.stage .box[data-box="${LT}"]`);
  await expect(box).toBeVisible();
  await expect(box).not.toHaveAttribute('data-state', 'rejected');
  await row.getByRole('button', { name: /^Reject/ }).click();
  await expect(box).toHaveAttribute('data-state', 'rejected');
  await expect(box).toContainText('rejected');
  await page.mouse.move(0, 0); // shown without pointing at the picture (other boxes' labels show on hover only)
  await expect(box.locator('span').first()).toHaveCSS('opacity', '1');
  await page.keyboard.press('Control+z');
  await expect(box).not.toHaveAttribute('data-state', 'rejected');
  await expect(box).not.toContainText('rejected');
  await resetFeedback(page);
});

// #601: a note drawn on the paused frame keeps what it points at; it round-trips and shows again on that frame.
test('a circle drawn on the lower third becomes the note mark, saved, and shown again after a reload', async ({ page }) => {
  const LT = 'graphic:lower-third:4a7c19e2b0';
  const row = page.getByRole('region', { name: 'Decisions', exact: true }).locator(`li.dec[data-id="${LT}"]`);
  await row.locator('button.body').click(); // the playhead into the lower third, paused
  await page.getByRole('button', { name: 'Add note', exact: true }).click();
  await page.getByRole('button', { name: 'Mark' }).click();
  await expect(page.getByRole('radiogroup', { name: 'Shape to draw' })).toBeVisible();
  const layer = page.getByTestId('marks');
  const r = (await layer.boundingBox())!;
  await page.mouse.move(r.x + r.width * 0.06, r.y + r.height * 0.75);
  await page.mouse.down();
  await page.mouse.move(r.x + r.width * 0.36, r.y + r.height * 0.86, { steps: 6 });
  await page.mouse.up();
  await expect(layer.locator('ellipse.draft')).toHaveCount(1);
  await page.getByLabel('Note at the playhead').fill('hold this two seconds longer');
  await page.keyboard.press('Enter');
  const sent = page.waitForRequest((q) => q.method() === 'POST' && /\/feedback\?/.test(q.url()));
  await page.getByRole('button', { name: /^Save feedback/ }).click();
  const note = ((await sent).postDataJSON() as { notes: { text: string; mark?: Record<string, unknown> }[] }).notes.find((n) => n.text === 'hold this two seconds longer')!;
  expect(note.mark).toMatchObject({ shape: 'circle', version: 'master' });
  expect((note.mark!.decisions as string[])[0]).toBe(LT); // the one it circles first, then the rest on screen
  expect(note.mark!.x0 as number).toBeCloseTo(0.06, 1);
  expect(note.mark!.y1 as number).toBeCloseTo(0.86, 1);
  expect(typeof note.mark!.src).toBe('number');
  await page.reload();
  await row.locator('button.body').click();
  await expect(layer.locator('ellipse.saved')).toHaveCount(1);
  await expect(layer).toContainText('hold this two seconds longer');
  await resetFeedback(page);
});

test('with the keyboard, a marked note points at the decision picked in the list', async ({ page }) => {
  const LT = 'graphic:lower-third:4a7c19e2b0';
  const row = page.getByRole('region', { name: 'Decisions', exact: true }).locator(`li.dec[data-id="${LT}"]`);
  await row.locator('button.body').focus();
  await page.keyboard.press('Enter');
  await page.keyboard.press('n');
  await page.getByRole('button', { name: 'Mark' }).focus();
  await page.keyboard.press('Enter');
  await page.getByLabel('Note at the playhead').fill('remove this graphic');
  await page.keyboard.press('Enter');
  const sent = page.waitForRequest((q) => q.method() === 'POST' && /\/feedback\?/.test(q.url()));
  await page.keyboard.press('Control+s');
  const note = ((await sent).postDataJSON() as { notes: { text: string; mark?: Record<string, unknown> }[] }).notes.find((n) => n.text === 'remove this graphic')!;
  expect(note.mark).toMatchObject({ shape: 'box', x0: 0.04, y0: 0.74, x1: 0.4, y1: 0.88 });
  expect((note.mark!.decisions as string[])[0]).toBe(LT);
  await resetFeedback(page);
});

test('clicking a decision seeks the player and marks it current', async ({ page }) => {
  const item = page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').nth(4);
  await item.locator('button.body').click();
  await expect(item).toHaveAttribute('aria-current', 'true');
});

test('sign off the cut', async ({ page }) => {
  // the toolbar says how far the sign-off is; its popover has a row per group, with a note and a Sign button
  const button = page.getByRole('button', { name: /^Signed \d\/3/ });
  await button.click();
  const cut = page.getByRole('dialog', { name: 'Sign-off' }).locator('[data-group="cut"]');
  await cut.getByLabel('Note for Cut').fill('Reads well');
  await cut.getByRole('button', { name: /^Sign( again)?$/ }).click();
  await expect(cut).toHaveAttribute('data-state', 'signed');
  await expect(button).toContainText(/Signed [1-3]\/3/);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Sign-off' })).toBeHidden();
  await expect(button).toBeFocused();
});

test('before / after at the playhead', async ({ page }) => {
  await page.getByRole('tab', { name: 'Before / after' }).click();
  await page.getByLabel('Stage to compare').selectOption('bokeh');
  await expect(page.getByRole('slider', { name: 'Before / after wipe' })).toBeVisible();
  await expect(page.locator('.ba img').first()).toBeVisible();
});

test('Review lets the person clear the selected reference while keeping the question', async ({ page }) => {
  const item = page.locator('li.dec').filter({ hasText: 'Piece 2' });
  await item.locator('button.body').click();
  await direct(page);
  const reference = page.getByRole('button', { name: /Remove reference to Piece 2, [0-9]+:[0-9]+/ });
  await expect(reference).toBeVisible();
  await reference.click();
  await expect(reference).toHaveCount(0);
  await expect(page.getByTestId('agent-question')).toBeVisible();
});

test('before / after offers a stage without pictures as off, with the reason and a re-run that keeps them (#455)', async ({ page }) => {
  await page.getByRole('tab', { name: 'Before / after' }).click();
  const pick = page.getByLabel('Stage to compare');
  const skin = pick.locator('option[value="skin"]');
  await expect(skin).toBeDisabled();
  await expect(skin).toHaveAttribute('title', /are removed once the master passes QA/);
  await expect(pick.locator('option[value="bokeh"]')).toBeEnabled();
  await expect(pick).toHaveValue('render');
  await expect(page.getByRole('slider', { name: 'Before / after wipe' })).toBeVisible();
  const keep = page.getByRole('button', { name: 'Re-run to keep them' });
  await expect(keep).toHaveAttribute('title', /render\.keep_mezzanine=true/);
  // answered here: a run started on the shared mock would hold the take for the tests after this one
  let body: unknown = null;
  await page.route(/\/api\/takes\/[^/]+\/run$/, async (route) => {
    body = route.request().postDataJSON();
    await route.fulfill({ status: 400, json: { rushes_json: 1, command: 'serve run', ok: false, data: null, error: { kind: 'usage', message: 'not in this test', fix: '' }, warnings: [] } });
  });
  await keep.click();
  await expect.poll(() => body).toMatchObject({ only: ['skin', 'bokeh'], force: true, set: ['render.keep_mezzanine=true'] });
});

test('a Review direction uses the picked decision in a normal change', async ({ page }) => {
  const piece = page.locator('li.dec').filter({ hasText: 'Piece 2' });
  await piece.locator('button.body').click();
  const box = await direct(page);
  await box.fill('Remove this.');
  const body = await submitChange(page, () => box.press('Enter'));
  expect(body).toMatchObject({ id: await piece.getAttribute('data-id'), text: 'Remove this.', mode: 'change' });
  const reply = page.getByTestId('thread-message').last();
  await expect(reply).toContainText('Changed: Remove this.');
  await reply.getByText('Undo').click();
  await expect(reply).toContainText('Undone.');
});

test('a direction nothing understands stays a note and says it was not applied', async ({ page }) => {
  const box = await direct(page);
  await box.fill('Make it feel more cinematic');
  await submitChange(page, () => box.press('Enter'));
  await expect(page.getByTestId('thread-message').last()).toContainText("I can't change that yet.");
});

// Apply after a reject or a restore (#454): apply names the stage, and the studio re-runs from it, with a toast.
test('rejecting a piece and restoring a removed sentence, then Apply, re-runs from the cut', async ({ page }) => {
  const list = page.getByRole('region', { name: 'Decisions', exact: true });
  await list.locator('li.dec').filter({ hasText: 'Piece 2' }).getByRole('button', { name: /^Reject/ }).click();
  await list.locator('li.dec').filter({ hasText: 'Removed' }).first().getByRole('button', { name: /^Reject/ }).click();
  const apply = applyButton(page);
  await expect(apply).toHaveText(/^Apply \d+ changes$/); // these two, and what earlier tests of this file left pending
  await expect(apply).toHaveAttribute('title', /then run the project again/);
  const started = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/run$/.test(new URL(r.url()).pathname));
  await apply.click();
  const body = (await started).postDataJSON();
  expect(body).toMatchObject({ profile: 'talking-head' });
  expect(body.from).toBeUndefined(); // no --from: the cache re-runs every stage that is out of date, not only the cut on
  await expect(page.getByRole('status').filter({ hasText: 'Feedback applied: running the project again from the cut' })).toBeVisible();
});

// Edit cuts (#602): the fixture's piece 3 starts at take 12.6 s (output 7.63 s); the removed sentence 2 runs 9.42-11.07 s.
// The detail tracks show the part of the video around the playhead: go near the target first, then drag there.
async function dragStart(page: Page, piece: number, toOut: number) {
  await page.getByRole('button', { name: 'Edit cuts' }).click();
  await seekOverview(page, toOut);
  const handle = page.getByRole('button', { name: `Drag the start of piece ${piece}` });
  await expect(handle).toBeInViewport();
  const h = (await handle.boundingBox())!;
  await page.mouse.move(h.x + h.width / 2, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(await detailX(page, toOut), h.y + h.height / 2, { steps: 6 });
  await page.mouse.up();
}

test('dragging a cut edge outwards proposes bringing the removed sentence back, as a decision change', async ({ page }) => {
  await dragStart(page, 3, 5.1);
  await expect(page.getByRole('region', { name: 'Shape the video' })).toContainText(/Piece 3 starts \d\.\d\d s earlier: brings back “The first thing you need to kn/);
  await page.getByRole('button', { name: /^Save feedback/ }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Feedback saved' })).toBeVisible();
  const fb = await page.evaluate(async () => (await (await fetch('/api/takes/sample-take/feedback?profile=talking-head')).json()).data);
  const d = fb.decisions.find((x: { id: string }) => x.id === 'cut:67c7441daa');
  expect(d.action).toBe('change');
  expect(d.edges.src0).toBeLessThan(10.25);
  expect(fb.notes.some((n: { text: string }) => n.text.includes('Piece 3'))).toBe(false); // not a note: a decision
});

// At a join the end of one piece and the start of the next share a time: both handles must still be reachable.
test('every cut handle can be grabbed, and a plain click on one is no drag', async ({ page }) => {
  await page.getByRole('button', { name: 'Edit cuts' }).click();
  const covered = await page.locator('[data-cut]').evaluateAll((els) =>
    els
      .filter((e) => {
        const r = e.getBoundingClientRect();
        return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) !== e;
      })
      .map((e) => e.getAttribute('aria-label')),
  );
  expect(covered).toEqual([]);
  await page.getByRole('button', { name: 'Drag the end of piece 2' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'That edge stays where it is' })).toHaveCount(0);
});

// #458: a click on the voice strip that lands on a cut handle seeks, as anywhere else on the strip; a press that
// wobbles less than the drag threshold is a click too. Neither proposes an edit or marks the feedback unsaved.
test('in Edit cuts a click on a cut handle seeks and proposes nothing', async ({ page }) => {
  await page.getByRole('button', { name: 'Edit cuts' }).click();
  const head = page.getByRole('slider', { name: 'Playhead' });
  const ruler = (await page.locator('.detail .ruler').boundingBox())!;
  const shape = page.getByRole('region', { name: 'Shape the video' });
  const save = page.getByRole('button', { name: /^Save feedback/ });
  // the file's earlier tests leave saved feedback behind: what matters is that the clicks add nothing to it
  const [proposed, saveName] = [await shape.textContent(), await save.getAttribute('aria-label')];
  for (const [name, wobble] of [['Drag the end of piece 2', 0], ['Drag the start of piece 3', 4]] as const) {
    await page.mouse.click(ruler.x + 2, ruler.y + ruler.height / 2); // the playhead to the start of the detail
    const was = await head.getAttribute('aria-valuetext');
    const b = (await page.getByRole('button', { name }).boundingBox())!;
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await page.mouse.down();
    if (wobble) await page.mouse.move(b.x + b.width / 2 + wobble, b.y + b.height / 2, { steps: 3 });
    await page.mouse.up();
    await expect(head).not.toHaveAttribute('aria-valuetext', was!);
  }
  await expect(page.getByRole('status').filter({ hasText: 'That edge stays where it is' })).toHaveCount(0);
  expect(await shape.textContent()).toBe(proposed);
  expect(await save.getAttribute('aria-label')).toBe(saveName); // not turned "(unsaved)"
});

// #459: the overview in source time shows what the cut took out of the take, open, with why; back in edit time the
// gaps close at their joins.
test('the overview in source time shows the removed spans with their reason, and closes them again', async ({ page }) => {
  const toggle = page.getByRole('button', { name: 'Source time' });
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  const over = page.getByTestId('overview');
  await expect(over).toHaveAttribute('data-view', 'edit');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await expect(over).toHaveAttribute('data-view', 'source');
  const gone = over.locator('.blk.gone');
  // the sample take: two retakes (the second with a filler and an aside to the editor in the same gap) and pauses
  expect(await gone.evaluateAll((els) => els.map((e) => e.getAttribute('data-reason')))).toEqual(['pause', 'pause', 'retake', 'retake', 'pause', 'pause', 'pause', 'pause', 'pause']);
  const retake = gone.filter({ hasText: 'retake' }).first();
  await expect(retake).toHaveAttribute('title', /^retake, \d+\.\d s: “The first thing you need to kn/);
  expect((await retake.boundingBox())!.width).toBeGreaterThan(10);
  // a click in a removed span seeks to the join it closes into (piece 3 starts at 7.6 s of the edit)
  const b = (await retake.boundingBox())!;
  await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
  await expect(page.getByRole('slider', { name: 'Playhead' })).toHaveAttribute('aria-valuetext', /^0:07\.6/);
  await toggle.click();
  await expect(over).toHaveAttribute('data-view', 'edit');
  await expect.poll(async () => (await retake.boundingBox())?.width ?? 0).toBeLessThan(1);
});

test('an edge dragged out into a wait brings the wait back', async ({ page }) => {
  // piece 5 starts at take 35.23 s, right after piece 4 (34.6 s): no sentence lies between them, only the wait
  await dragStart(page, 5, 16.4);
  await expect(page.getByRole('region', { name: 'Shape the video' })).toContainText(/Piece 5 starts \d\.\d\d s earlier: brings in \d\.\d s/);
});

test('a cut drag that would change nothing is refused with the reason', async ({ page }) => {
  // An edge an earlier test saved opens the timeline, and what comes after it lies later there. Dropping what is shown was
  // not enough: right after the load it is not there yet, and comes later.
  await resetFeedback(page);
  await page.reload();
  await expect(page.locator('.lane.wave')).toBeVisible();
  await expect(page.locator('.lane.wave [data-changed]')).toHaveCount(0);
  // a little later than where piece 5 starts: past the middle of no sentence
  await dragStart(page, 5, 17.3);
  await expect(page.getByRole('status').filter({ hasText: 'That edge stays where it is' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Shape the video' })).not.toContainText('Piece 5');
});

// The mock is shared by the file's tests and refuses Apply while a run holds the take (like serve): end it first.
const cancelRuns = (page: Page) =>
  page.evaluate(async () => {
    for (const r of (await (await fetch('/api/runs')).json()).data as { run_id: string; state: string }[])
      if (r.state === 'running' || r.state === 'paused') await fetch(`/api/runs/${r.run_id}/cancel`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  });

// on a server of its own: what Apply wrote stays, and the same reject and drag would then change nothing
ownServer('after Apply the drag leaves the pending list and the file, and a second Apply re-runs nothing', async ({ page }) => {
  await cancelRuns(page);
  // a reject of its own: once applied it still shows as a vote, so there is something to Apply again
  const rejected = page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').filter({ hasText: 'Caption' }).first();
  await rejected.getByRole('button', { name: /^Reject/ }).click();
  await expect(rejected).toHaveAttribute('data-state', 'rejected');
  await dragStart(page, 3, 5.1);
  const shape = page.getByRole('region', { name: 'Shape the video' });
  await expect(shape).toContainText('Piece 3 starts');
  const runs: string[] = [];
  page.on('request', (r) => {
    if (r.method() === 'POST' && /\/api\/takes\/sample-take\/run$/.test(new URL(r.url()).pathname)) runs.push(r.url());
  });
  await expect(applyButton(page)).toHaveAttribute('title', /run the project again from the cut/);
  await applyButton(page).click();
  await expect(page.getByRole('status').filter({ hasText: 'Feedback applied: running the project again from the cut' })).toBeVisible();
  await expect(shape).not.toContainText('Piece 3 starts');
  const fb = await page.evaluate(async () => (await (await fetch('/api/takes/sample-take/feedback?profile=talking-head')).json()).data);
  expect(fb.decisions.find((x: { id: string }) => x.id === 'cut:67c7441daa')).toBeUndefined();
  expect(runs).toHaveLength(1);
  await cancelRuns(page);
  await expect(rejected).toHaveAttribute('data-state', 'rejected');
  await applyButton(page).click();
  await expect(page.getByRole('status').filter({ hasText: 'nothing re-runs' })).toBeVisible();
  expect(runs).toHaveLength(1);
});

test('a note draft moves with its original time to the one Agent box without sending', async ({ page }) => {
  await expect(page.getByLabel('Note at the playhead')).toHaveCount(0);
  await page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').nth(5).locator('button.body').click();
  await page.keyboard.press('n');
  const note = page.getByLabel('Note at the playhead');
  await expect(note).toBeFocused();
  const time = (await note.getAttribute('placeholder'))!.match(/\d+:\d+\.\d+/)![0];
  await note.fill('Shorten this pause');
  await page.getByRole('button', { name: 'Send to agent' }).click();
  const box = page.getByLabel('Message to Rushes');
  await expect(box).toBeFocused();
  await expect(box).toHaveValue('Shorten this pause');
  await expect(page.getByRole('button', { name: 'Remove reference to ' + time })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Agent' })).toHaveCount(0);
  await expect(note).toHaveCount(0);
});

// A video without speech: its pieces have no words, only their picture and why they were chosen.
test('pieces without words are listed with their reason, and can be rejected and dragged', async ({ page }) => {
  await page.route(/\/review-pack\?/, async (route) => {
    const r = await route.fetch();
    const body = await r.json();
    body.data.cuts = body.data.cuts.map((c: Record<string, unknown>) => ({ ...c, sids: [], text: undefined, sentences: undefined, reason: 'Chosen for its movement: 84 of 100' }));
    body.data.removed = [];
    await route.fulfill({ response: r, json: body });
  });
  await page.route(/\/edl\?/, async (route) => {
    const r = await route.fetch();
    const body = await r.json();
    const edl = body.data ?? body;
    edl.pieces = edl.pieces.map((p: Record<string, unknown>) => ({ ...p, sids: [] }));
    await route.fulfill({ response: r, json: body });
  });
  await resetFeedback(page);
  await page.reload();
  const row = page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').filter({ hasText: 'Piece 3' });
  await expect(row).toContainText('Chosen for its movement: 84 of 100');
  await row.getByRole('button', { name: /^Reject/ }).click();
  await expect(row).toHaveAttribute('data-state', 'rejected');
  await page.keyboard.press('Control+z');
  await dragStart(page, 3, 6.6);
  await expect(page.getByRole('region', { name: 'Shape the video' })).toContainText(/Piece 3 starts \d\.\d\d s earlier: brings in \d\.\d s/);
});

// A dragged edge stays blue until the change is applied, dropped or undone.
test('a dragged cut stays in the timeline until it is undone, also after a reload', async ({ page }) => {
  await resetFeedback(page);
  await page.reload();
  const yours = rgb(THEMES.dark.you);
  const band = page.locator('.lane.wave [data-changed="2-in"]');
  const handle = page.getByRole('button', { name: 'Drag the start of piece 3' });
  await dragStart(page, 3, 5.1);
  await expect(band).toBeVisible();
  await expect(handle).toHaveCSS('background-color', yours);
  await expect(page.getByTestId('playhead')).toHaveCSS('background-color', rgb(THEMES.dark.here));
  expect((await band.boundingBox())!.width).toBeGreaterThan(50); // still open, not back at the join
  await page.reload();
  await seekOverview(page, 5.1);
  await expect(band).toBeVisible(); // not saved, not in Edit cuts: still shown
  await expect(band).toHaveCSS('border-left-color', yours);
  await page.emulateMedia({ colorScheme: 'light' });
  await expect(band).toHaveCSS('border-left-color', rgb(THEMES.light.you));
  await expect(page.getByTestId('playhead')).toHaveCSS('background-color', rgb(THEMES.light.here));
  await expect(page.getByRole('button', { name: /^Save feedback/ })).toHaveAccessibleName('Save feedback (unsaved)');
  await page.keyboard.press('Control+z');
  await expect(band).toHaveCount(0);
  await page.getByRole('button', { name: 'Edit cuts' }).click();
  await expect(handle).not.toHaveCSS('background-color', rgb(THEMES.light.you));
});

// #849: what the finished video did with the storyboard that was approved, each difference with its reason
test('says how many parts are as approved, and why one is not', async ({ page }) => {
  const parts = { parts: 12, as_approved: 11, faults: 0, text: '', looked_at: {}, differences: [
    { part: 4, id: 'beat:04', title: 'The first test', what: 'The picture', state: 'adjusted', why: 'the clip is 3.1 s, you asked for 4.5 s; the file ends there' },
  ] };
  let match: object | undefined = parts;
  let without: object[] = [];
  await page.route('**/api/takes/sample-take/qa?*', (r) =>
    r.fulfill({ contentType: 'application/json', body: JSON.stringify({ rushes_json: 1, command: 'serve qa', ok: true, error: null, warnings: [], data: { pass: true, info: match ? { storyboard_match: match, storyboard_left_out: without } : {} } }) }));
  await page.reload();
  const box = page.getByTestId('storyboard-match');
  await expect(box).toContainText('11 of 12 parts as approved');
  await expect(box.getByRole('listitem')).toBeHidden();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/match-closed.png` });
  await box.getByText('See the difference').click();
  await expect(box.getByRole('listitem')).toHaveText(/Part 4, “The first test”.*The clip is 3\.1 s, you asked for 4\.5 s; the file ends there\./);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/match-open.png` });
  await page.setViewportSize({ width: 393, height: 852 });
  await box.scrollIntoViewIfNeeded();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/match-phone.png` });
  await page.setViewportSize({ width: 1600, height: 1000 });
  match = { ...parts, faults: 1, differences: [{ ...parts.differences[0], state: 'fault', why: 'part 5 is heard there instead' }] };
  await page.reload();
  await expect(box.getByRole('listitem')).toContainText('Part 5 is heard there instead. No reason was given.');
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/match-fault.png` });
  match = { ...parts, as_approved: 12, differences: [] };
  await page.reload();
  await expect(box).toHaveText('All 12 parts as approved');
  // #1088: pictures of the style that the approved storyboard leaves out
  without = [{ file: 'wall.mp4', part: 2, title: 'The wall', word: 'the wall' }, { file: 'low-water.mp4', part: 5, title: '', word: 'low water' }];
  await page.reload();
  await box.getByText('2 pictures of your taste are not in the storyboard you approved').click();
  await expect(box.getByRole('listitem').first()).toHaveText(/wall.*Part 2, “The wall”, when “the wall” is said\./);
  await expect(box.getByRole('button', { name: 'Add them in the storyboard' })).toBeVisible();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/left-out.png` });
  without = [];
  match = { ...match, how: [
    { what: 'What is said', how: 'heard in the finished video (14 places)', seen: true },
    { what: 'Music', how: 'compared in the plan of the edit, not in the finished video', seen: false },
  ] };
  await page.reload();
  await expect(box.getByText('Music')).toBeHidden();
  await box.getByText('How this was checked').click();
  await expect(box.locator('dl')).toContainText('Compared in the plan of the edit, not in the finished video');
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/match-how.png` });
  // what the finished video does not show clearly is said, and is no fault
  match = { ...match, unsure: [{ part: 7, id: 'beat:07', title: 'Yes', what: 'What is said', why: 'its sound is too short, too quiet or too much covered to be recognised' }] };
  await page.reload();
  await expect(box).toContainText('All 12 parts as approved');
  await expect(box).toContainText('1 could not be told');
  await expect(box.getByRole('listitem')).toBeHidden();
  await box.getByText('How this was checked').first().click();
  await expect(box.getByRole('listitem')).toHaveText(/Part 7, “Yes”.*Its sound is too short/);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/match-unsure.png` });
  await page.setViewportSize({ width: 393, height: 852 });
  await box.scrollIntoViewIfNeeded();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/match-unsure-phone.png` });
  await page.setViewportSize({ width: 1600, height: 1000 });
  match = undefined;
  await page.reload();
  await expect(page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').first()).toBeVisible();
  await expect(box).toHaveCount(0);
});

test('shows plugin choices beside the finished video and distinguishes uncertain comparisons', async ({ page }) => {
  const match = {
    parts: 3, as_approved: 2, faults: 0,
    differences: [{ part: 2, what: 'The plugin', state: 'adjusted', why: 'the recording was kept' }],
    plugins: [
      { part: 1, title: 'Opening', suggested: 'graphics/cinetic', used: 'graphics/cinetic', version: '3.0.0', licence: 'MIT', comparison: 'Visible', similarity: 0.99 },
      { part: 2, title: 'The rhythm', suggested: 'graphics/hyperframes', used: 'recording', why: 'Drawing took too long.', comparison: 'Recording' },
      { part: 3, title: 'The ending', suggested: 'graphics/hyperframes', used: 'graphics/hyperframes', comparison: 'Could not tell' },
    ],
  };
  await page.route('**/api/takes/sample-take/qa?*', r => r.fulfill({ json: { ok: true, data: { info: { storyboard_match: match } } } }));
  await page.reload();
  const box = page.getByTestId('storyboard-match');
  await expect(box.locator('.plugins')).toBeHidden();
  await box.getByText('Plugins in the finished video').click();
  await expect(box.locator('.plugins')).toBeVisible();
  await expect(box.locator('img[data-product="graphics/cinetic"][alt=""]')).toHaveCount(2);
  await expect(box.locator('img[data-product="recording"]')).toHaveCount(0);
  await expect(box).toContainText('Used Cinetic 3.0.0 · MIT');
  await expect(box).toContainText('Visible · 99% similar');
  await expect(box).toContainText('Suggested HyperFrames');
  await expect(box).toContainText('Used recording');
  await expect(box).toContainText('Why it changed Drawing took too long.');
  await expect(box).toContainText('Could not tell');
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await box.scrollIntoViewIfNeeded();
    expect(await box.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/plugins-proof-${width}.png` });
  }
});

// What a dragged edge brings back opens the lane at its cut; the pieces before it are never covered.
test.describe('a cut edge dragged into a wait opens the lane', () => {
  const wave = '.lane.wave';
  const box = async (page: Page, sel: string) => (await page.locator(sel).first().boundingBox())!;
  /** The timeline says itself when it is at rest: two equal positions in a row may only mean that no frame was drawn. */
  const settled = (page: Page) => expect(page.locator('.tl .stretch.live')).toHaveCount(0);
  /** Presses the handle and pulls it `px` sideways; the hand stays down. */
  async function pull(page: Page, name: string, px: number) {
    const handle = page.getByRole('button', { name, exact: true });
    const h = (await handle.boundingBox())!;
    const y = h.y + h.height / 2;
    await page.mouse.move(h.x + h.width / 2, y);
    await page.mouse.down();
    await page.mouse.move(h.x + h.width / 2 + px, y, { steps: 8 });
    expect(Math.abs((await handle.boundingBox())!.x - h.x - px)).toBeLessThan(1); // under the hand
  }
  const mark = (page: Page, n: number) => page.locator('.marks [data-mark^="cut:"]').filter({ hasText: `Piece ${n}` });
  test.beforeEach(async ({ page }) => {
    await resetFeedback(page);
    await page.reload();
    await page.getByRole('button', { name: 'Edit cuts' }).click();
    await seekOverview(page, 16.4);
  });

  test('beside the piece before it, with its own sound and its length', async ({ page }) => {
    const later = (await mark(page, 5).boundingBox())!;
    const lane = await box(page, wave);
    await pull(page, 'Drag the start of piece 5', -40);
    const band = `${wave} [data-changed="4-in"]`;
    const beside = async () => {
      const [b, four, five] = [await box(page, band), (await mark(page, 4).boundingBox())!, (await mark(page, 5).boundingBox())!];
      expect(Math.abs(four.x + four.width - b.x)).toBeLessThan(1.5); // starts where piece 4 ends
      expect(Math.abs(b.x + b.width - five.x)).toBeLessThan(1.5); // and ends where piece 5 began
      return { b, five };
    };
    const held = await beside();
    expect(Math.abs(held.five.x - later.x)).toBeLessThan(1); // the hand's own side of the cut stays
    expect(held.b.width).toBeGreaterThan(35);
    await expect(page.locator(`${band} path`)).toHaveAttribute('d', /^M/);
    const [play, over] = [await box(page, '[data-testid=playhead]'), await box(page, '[data-testid=overview]')];
    expect(play.y).toBeGreaterThan(over.y + over.height - 1); // the overview has its own line while the detail is held
    await page.mouse.up();
    await settled(page);
    const { b } = await beside();
    expect(Math.abs(b.width - held.b.width)).toBeLessThan(0.5);
    expect((await box(page, '[data-testid=playhead]')).y).toBeLessThan(over.y + 1); // one line again
    expect((await box(page, wave)).width).toBe(lane.width);
    await page.keyboard.press('Control+z');
    await expect(page.locator(band)).toHaveCount(0);
    await expect.poll(async () => Math.abs((await mark(page, 5).boundingBox())!.x - later.x)).toBeLessThan(1);
  });

  test('an end pulled out opens after its piece, and what is cut off stays inside its piece', async ({ page }) => {
    const four = (await mark(page, 4).boundingBox())!;
    await pull(page, 'Drag the end of piece 4', 40);
    const b = await box(page, `${wave} [data-changed="3-out"]`);
    expect(Math.abs(b.x - (four.x + four.width))).toBeLessThan(1.5);
    expect((await mark(page, 4).boundingBox())!.x).toBeCloseTo(four.x, 0);
    expect((await mark(page, 5).boundingBox())!.x).toBeGreaterThan(four.x + four.width + 35);
    await page.mouse.move(four.x + four.width - 46, b.y + b.height / 2, { steps: 5 }); // back past the cut: shorter
    const less = await box(page, `${wave} [data-changed="3-out"].less`);
    expect(less.x + less.width).toBeLessThan(four.x + four.width + 1.5);
    expect(Math.abs((await mark(page, 5).boundingBox())!.x - four.x - four.width)).toBeLessThan(1.5); // closed again
    await page.mouse.up();
  });

  test('what is saved is the edge where the hand left it, whatever the lane shows', async ({ page }) => {
    const [t0, t1] = await page.locator('.tl .detail').evaluate((el) => [Number((el as HTMLElement).dataset.t0), Number((el as HTMLElement).dataset.t1)]);
    const perPx = (t1 - t0) / (await box(page, wave)).width;
    const { src0, id } = await page.evaluate(async () => (await (await fetch('/api/takes/sample-take/review-pack?profile=talking-head')).json()).data.cuts.sort((a: { out0: number }, b: { out0: number }) => a.out0 - b.out0)[4]);
    const save = async () => {
      const post = page.waitForRequest((r) => r.method() === 'POST' && /\/feedback$/.test(new URL(r.url()).pathname));
      await page.getByRole('button', { name: /^Save feedback/ }).click();
      return (await post).postDataJSON().decisions.find((d: { id: string }) => d.id === id).edges;
    };
    await pull(page, 'Drag the start of piece 5', -40);
    await page.mouse.up();
    expect(Math.abs((await save()).src0 - (src0 - 40 * perPx))).toBeLessThan(0.0021);
    // a second pull of the open edge starts from where the first left it
    await settled(page);
    await pull(page, 'Drag the start of piece 5', 15);
    await page.mouse.up();
    expect(Math.abs((await save()).src0 - (src0 - 25 * perPx))).toBeLessThan(0.0031);
  });

  test('with less motion a change is on screen at once, not a frame later', async ({ page }) => {
    // moved and measured in one go, with no frame between: how fast the machine draws does not matter
    const lag = () => page.locator(`${wave} .strip`).evaluate((el) => {
      const was = el.getBoundingClientRect().x;
      el.style.transform = `translateX(${new DOMMatrix(getComputedStyle(el).transform).e - 50}px)`;
      return el.getBoundingClientRect().x - was + 50;
    });
    await page.emulateMedia({ reducedMotion: 'reduce' }); // the system's setting
    expect(Math.abs(await lag())).toBeLessThan(0.1);
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await page.evaluate(() => { document.documentElement.dataset.motion = 'reduce'; }); // the studio's own
    expect(Math.abs(await lag())).toBeLessThan(0.1);
  });

  test('two at once, dropping one closes only that one, and less motion settles at once', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await pull(page, 'Drag the start of piece 5', -40);
    await page.mouse.up();
    await pull(page, 'Drag the end of piece 3', 20);
    await page.mouse.up();
    await expect(page.locator(`${wave} [data-changed]`)).toHaveCount(2);
    const shape = page.getByRole('region', { name: 'Shape the video' });
    await shape.locator('.proposed li').filter({ hasText: 'Piece 3' }).getByRole('button').click();
    await expect(page.locator(`${wave} [data-changed]`)).toHaveCount(1);
    await expect(page.locator(`${wave} [data-changed="4-in"]`)).toBeVisible();
    await page.getByRole('slider', { name: 'Playhead' }).press('ArrowRight'); // the keys still move the playhead in the video's own time
    await expect(page.getByRole('slider', { name: 'Playhead' })).toHaveAttribute('aria-valuetext', /^0:17\./);
  });
});

ownServer('subtitles under Look wait for Apply and can be undone', async ({ page }) => {
  await page.getByRole('button', { name: 'Look', exact: true }).click();
  const subs = page.getByRole('group', { name: 'Subtitles' });
  await expect(subs.locator('svg, img, i')).toHaveCount(0);
  await expect(subs.getByLabel('On', { exact: true })).toBeChecked();
  await subs.getByLabel('Off').check();
  await expect(applyButton(page)).toBeVisible();
  await page.keyboard.press('Control+z');
  await expect(subs.getByLabel('On', { exact: true })).toBeChecked();
  await subs.getByLabel('Only in Shorts').check();
  await cancelRuns(page);
  await applyButton(page).click();
  await expect(applyButton(page)).toHaveCount(0);
  await page.reload();
  await page.getByRole('button', { name: 'Look', exact: true }).click();
  await expect(subs.getByLabel('Only in Shorts')).toBeChecked();
});

test('an open inspector leaves room for the player below 1400 px', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  const inspector = page.locator('.inspector');
  if (!await inspector.isVisible()) await page.getByRole('button', { name: 'Show the inspector' }).click();
  await expect(inspector).toBeVisible();
  const video = page.locator('.review video').first();
  await expect(video).toBeVisible();
  expect(await video.evaluate(v => v.getBoundingClientRect().right)).toBeLessThanOrEqual((await inspector.boundingBox())!.x);
});

test('one prepared frame compares camera and captions, including undo, without a run', async ({ page }) => {
  let reads = 0, runs = 0;
  await page.route('**/api/contract', async route => {
    const json = await (await route.fetch()).json();
    json.data.serve.capabilities.live_edit = true;
    await route.fulfill({ json });
  });
  await page.route('**/look-frame?*', async route => {
    reads++;
    const img = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="9"><rect width="16" height="9" fill="white"/></svg>');
    await route.fulfill({ json: { ok: true, data: { at: .5, main: img, cam: img, mask: img, role: 'cam', settings: {} } } });
  });
  page.on('request', r => { if (r.method() === 'POST' && /\/run(s)?\b/.test(r.url())) runs++; });
  await page.reload();
  const press = (name: string) => page.getByRole('button', { name, exact: true }).click();
  await press('Look');
  for (const [name, id] of [['Rounded', 'rounded'], ['Circle', 'circle'], ['Cutout', 'cutout'], ['Background blur', 'blur']]) {
    await press(name);
    await expect(page.locator('.comparison svg')).toHaveAttribute('data-camera', id);
  }
  await page.keyboard.press('Control+z');
  await expect(page.locator('.comparison svg')).toHaveAttribute('data-camera', 'cutout');
  await page.getByRole('group', { name: 'Compare looks' }).getByText('Captions').click();
  await press('Spoken word');
  await expect(page.locator('.comparison svg')).toHaveAttribute('data-caption', 'spoken');
  await expect(page.locator('.comparison text')).not.toBeEmpty();
  await press('Look');
  await expect(page.locator('.comparison')).toHaveCount(0);
  expect([reads, runs]).toEqual([1, 0]);
});
