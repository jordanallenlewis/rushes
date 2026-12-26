import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { focusHome, keepFocus } from '../../src/lib/focusKeep';

let stop: () => void;
const $ = (q: string) => document.querySelector<HTMLElement>(q)!;
const settled = async () => { await vi.advanceTimersByTimeAsync(100); };
beforeEach(() => {
  vi.useFakeTimers();
  document.body.innerHTML = `<button id="nav">nav</button><div id="content"><header><button id="tool">t</button></header><main id="main">
    <ul>${[1, 2, 3].map((i) => `<li id="row${i}"><button id="open${i}">open</button><div><button id="more${i}" aria-haspopup="menu">more</button></div></li>`).join('')}</ul><p id="text">x</p></main></div>`;
  stop = keepFocus();
});
afterEach(() => { stop(); vi.useRealTimers(); document.body.innerHTML = ''; });

it('goes to the same control of the next row when a row is gone, and of the one before the last', async () => {
  $('#more2').focus(); $('#row2').remove(); await settled();
  expect(document.activeElement).toBe($('#more3'));
  $('#row3').remove(); await settled();
  expect(document.activeElement).toBe($('#more1'));
  $('#row1').remove(); await settled();
  expect(document.activeElement).toBe($('#main')); // no row is left
});
it('gives the focus of a closed dialog back to what opened it, also through its menu', async () => {
  $('#row1 div').insertAdjacentHTML('beforeend', '<div role="menu"><button id="item">Rename</button></div>');
  $('#item').focus();
  document.body.insertAdjacentHTML('beforeend', '<div id="wrap"><div role="dialog"><input id="name"></div></div>');
  $('#row1 [role="menu"]').remove();
  $('#name').focus(); $('#wrap').remove(); await settled();
  expect(document.activeElement).toBe($('#more1'));
});
it('goes to the page when a dialog was opened with a key and nothing had the focus', async () => {
  document.body.insertAdjacentHTML('beforeend', '<div role="dialog" tabindex="-1" id="sheet"></div>');
  $('#sheet').focus(); $('#sheet').remove(); await settled();
  expect(document.activeElement).toBe($('#main'));
});
it('never picks another action for a button that is gone', async () => {
  $('#open1').focus(); $('#open1').remove(); await settled();
  expect(document.activeElement).toBe($('#main'));
});
it('leaves the focus where somebody put it', async () => {
  $('#open1').focus(); $('#row1').remove(); $('#nav').focus(); await settled();
  expect(document.activeElement).toBe($('#nav'));
});
it('a press beside everything is no loss', async () => {
  $('#open1').focus(); $('#open1').blur(); await settled();
  $('#row1').remove(); await settled();
  expect(document.activeElement).toBe(document.body);
});
it('the main part is the page after its toolbar', () => {
  focusHome();
  expect(document.activeElement).toBe($('#main'));
  $('#main').remove(); focusHome();
  expect(document.activeElement).toBe($('#content'));
});

it('returns to More when the focused menu item becomes disabled', async () => {
  $('#row1 div').insertAdjacentHTML('beforeend', '<div role="menu"><button id="undo">Undo</button></div>');
  const undo = $('#undo');
  undo.focus();
  undo.blur();
  undo.setAttribute('disabled', '');
  await settled();
  expect(document.activeElement).toBe($('#more1'));
});
