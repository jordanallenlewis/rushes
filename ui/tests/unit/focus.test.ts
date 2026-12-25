import { afterEach, describe, expect, it, vi } from 'vitest';
import { closeOnLeave, focusTrap, giveBack, tabInside, tabStops } from '../../src/lib/focusTrap';
import { roving, step } from '../../src/lib/roving';
import { pressing } from '../../src/lib/commands.svelte';

const page = (html: string) => { document.body.innerHTML = html; return document.body.firstElementChild as HTMLElement; };
const names = (list: HTMLElement[]) => list.map((el) => el.id);
const tab = (shiftKey = false) => new KeyboardEvent('keydown', { key: 'Tab', shiftKey, bubbles: true, cancelable: true });
const at = () => document.activeElement?.id;
afterEach(() => { document.body.innerHTML = ''; delete document.documentElement.dataset.focus; });

describe('what Tab stops at', () => {
  it('is every control that can be used, in the order of the page, and not only buttons', () => {
    const box = page(`<div><a id="a" href="#x">a</a><button id="b"></button><button id="off" disabled></button><input id="c" type="checkbox"><select id="d"></select>
      <button id="gone" tabindex="-1"></button><p tabindex="-1" id="p"></p><div inert><button id="inert"></button></div><textarea id="e"></textarea></div>`);
    expect(names(tabStops(box))).toEqual(['a', 'b', 'c', 'd', 'e']);
  });
  it('is the heading of a part that is shut, and not what is in it', () => {
    const box = page('<div><details><summary id="s"></summary><button id="in"></button></details><details open><summary id="t"></summary><button id="out"></button></details></div>');
    expect(names(tabStops(box))).toEqual(['s', 't', 'out']);
  });
  it('is the chosen one of a group of radio buttons, or the first when none is', () => {
    const box = page('<form><input id="a" type="radio" name="x"><input id="b" type="radio" name="x" checked><input id="c" type="radio" name="y"><input id="d" type="radio" name="y"></form>');
    expect(names(tabStops(box))).toEqual(['b', 'c']);
  });
});

describe('Tab in a dialog', () => {
  it('goes round, forwards and backwards, and on from a heading that has the focus', () => {
    const box = page('<div tabindex="-1"><button id="a"></button><h2 id="h" tabindex="-1"></h2><input id="b" type="checkbox"><button id="c"></button></div>');
    document.getElementById('a')!.focus();
    for (const want of ['b', 'c', 'a']) { tabInside(box, tab()); expect(at()).toBe(want); }
    for (const want of ['c', 'b', 'a']) { tabInside(box, tab(true)); expect(at()).toBe(want); }
    document.getElementById('h')!.focus();
    tabInside(box, tab()); expect(at()).toBe('b');
    document.getElementById('h')!.focus();
    tabInside(box, tab(true)); expect(at()).toBe('a');
    box.focus();
    tabInside(box, tab()); expect(at()).toBe('a');
  });
  it('stays in a dialog without a control, and leaves other keys alone', () => {
    const box = page('<div tabindex="-1"><p>words</p></div>');
    box.focus();
    const e = tab();
    tabInside(box, e);
    expect(e.defaultPrevented).toBe(true);
    const letter = new KeyboardEvent('keydown', { key: 'a', cancelable: true });
    tabInside(box, letter);
    expect(letter.defaultPrevented).toBe(false);
  });
  it('gives the focus back to what had it, or to the page when that is gone', async () => {
    document.body.innerHTML = '<main></main><button id="open"></button><div id="box"><button id="in"></button></div>';
    document.getElementById('open')!.focus();
    const trap = focusTrap(document.getElementById('box')!, () => undefined);
    expect(at()).toBe('in');
    trap.destroy();
    await vi.waitFor(() => expect(at()).toBe('open'));
    document.getElementById('open')!.remove();
    giveBack(null);
    expect(document.activeElement?.tagName).toBe('MAIN');
  });

  it('gives the focus back only when nobody has it: a dialog that opened meanwhile keeps it', async () => {
    page('<main><button id="open"></button><div id="box"><button id="in"></button></div><input id="next"></main>');
    document.getElementById('open')!.focus();
    const trap = focusTrap(document.getElementById('box')!, () => {});
    expect(at()).toBe('in');
    trap.destroy();
    document.getElementById('box')!.remove();
    document.getElementById('next')!.focus();
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
    expect(at()).toBe('next');
    giveBack(document.getElementById('open'));
    expect(at()).toBe('next');
    document.getElementById('next')!.blur();
    giveBack(document.getElementById('open'));
    expect(at()).toBe('open');
  });
});

it('a popover closes when Tab leaves it, not when a press or a disabled button takes the focus away', () => {
  const box = page('<div><button id="a"></button><button id="b"></button></div>');
  document.body.insertAdjacentHTML('beforeend', '<button id="after"></button>');
  const close = vi.fn();
  const off = closeOnLeave(box, close);
  document.getElementById('a')!.focus();
  document.dispatchEvent(tab());
  document.getElementById('b')!.focus();
  expect(close).not.toHaveBeenCalled();
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
  document.getElementById('b')!.blur();
  expect(close).not.toHaveBeenCalled();
  document.getElementById('b')!.focus();
  document.dispatchEvent(tab());
  document.getElementById('after')!.focus();
  expect(close).toHaveBeenCalledOnce();
  off.destroy();
});

describe('a row of tabs or choices', () => {
  it('knows where a key leads', () => {
    expect(['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp', 'Home', 'End', 'a'].map((k) => step(k, 0, 3))).toEqual([1, 1, 2, 2, 0, 2, null]);
    expect(step('ArrowRight', 0, 0)).toBeNull();
  });
  it('is one stop, the chosen one; the arrows move in it and skip what cannot be used', () => {
    const row = page('<div role="tablist"><button id="a" role="tab" aria-selected="false"></button><button id="b" role="tab" aria-selected="true"></button><button id="c" role="tab" disabled></button><button id="d" role="tab"></button></div>');
    const pressed = vi.fn();
    row.addEventListener('click', (e) => pressed((e.target as HTMLElement).id));
    const use = roving(row);
    expect(names(tabStops(row))).toEqual(['b']);
    document.getElementById('b')!.focus();
    const key = (k: string) => document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
    key('ArrowRight');
    expect(at()).toBe('d');
    expect(names(tabStops(row))).toEqual(['d']);
    expect(pressed).not.toHaveBeenCalled(); // Enter opens it
    use.update(true);
    key('Home');
    expect(at()).toBe('a');
    expect(pressed).toHaveBeenCalledWith('a'); // a choice follows the arrows
    use.destroy();
  });
});

describe('Space and Enter', () => {
  const on = (html: string, key = ' ', more = {}) => { page(html); return pressing({ target: document.querySelector('[id="x"]'), key, ctrlKey: false, metaKey: false, altKey: false, ...more } as unknown as KeyboardEvent); };
  it('belong to the control the keyboard is on', () => {
    expect(on('<button id="x"></button>')).toBe(true);
    expect(on('<button><span id="x"></span></button>', 'Enter')).toBe(true);
    expect(on('<a href="#" id="x"></a>', 'Enter')).toBe(true);
    expect(on('<a href="#" id="x"></a>')).toBe(false); // a browser follows a link with Enter only
    expect(on('<div id="x"></div>')).toBe(false);
    expect(on('<button id="x"></button>', 'k')).toBe(false);
    expect(on('<button id="x"></button>', 'Enter', { ctrlKey: true })).toBe(false);
  });
  it('are the player’s after a click, and on what says that Space is the view’s', () => {
    expect(on('<button id="x" data-space="view"></button>')).toBe(false);
    document.documentElement.dataset.focus = 'pointer';
    expect(on('<button id="x"></button>')).toBe(false);
  });
});
