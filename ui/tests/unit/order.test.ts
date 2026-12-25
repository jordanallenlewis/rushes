import { afterEach, expect, it } from 'vitest';
import { place } from '../../src/lib/order';

afterEach(() => { document.body.innerHTML = ''; });

it('moves an element to its new place with its focus and its scroll, also where a browser can only insert', () => {
  document.body.innerHTML = '<div id="all"><ul id="list"><li><button>one</button></li></ul><p id="picture"></p></div>';
  const [all, list, picture] = ['all', 'list', 'picture'].map((id) => document.getElementById(id)!);
  const button = list.querySelector('button')!;
  button.focus();
  list.scrollTop = 40;
  place(list, all, null);
  expect([...all.children].map((el) => el.id)).toEqual(['picture', 'list']);
  expect(document.activeElement).toBe(button);
  expect(list.scrollTop).toBe(40);
  place(list, all, picture);
  expect([...all.children].map((el) => el.id)).toEqual(['list', 'picture']);
  expect(document.activeElement).toBe(button);
});
