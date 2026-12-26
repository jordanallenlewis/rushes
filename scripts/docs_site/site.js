// The menu on a small screen, the copy buttons and the search. The pages read fine without any of it.
const up = document.body.dataset.up;
const menu = document.getElementById("menu");
const button = document.getElementById("menu-button");

const now = menu.querySelector("[aria-current]");
const reveal = () => (menu.scrollTop = now ? now.offsetTop - menu.clientHeight / 2 : 0);

function show(open) {
  menu.classList.toggle("open", open);
  button.setAttribute("aria-expanded", String(open));
  if (open) reveal();
}
reveal();
button.addEventListener("click", () => show(!menu.classList.contains("open")));

for (const b of document.querySelectorAll(".copy")) {
  b.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(b.parentElement.querySelector("pre").innerText);
      b.textContent = "Copied";
    } catch {
      b.textContent = "Not copied";
    }
    setTimeout(() => (b.textContent = "Copy"), 1500);
  });
}

const input = document.getElementById("find");
const list = document.getElementById("found");
let entries;
let chosen = -1;

async function load() {
  entries ??= fetch(`${up}/search.json`).then((r) => (r.ok ? r.json() : Promise.reject(new Error(r.status))));
  try {
    return await entries;
  } catch {
    entries = undefined; // ask again at the next letter
    return null;
  }
}

// Guides first, lists of parts last: most people who search want to do something.
const FIRST = { "how-to": 3, tutorials: 3, components: -4 };

function score([url, title, heading, words], terms) {
  let sum = 10 + (FIRST[url.split("/")[0]] ?? 0);
  for (const t of terms) {
    const [h, p, w] = [heading.toLowerCase(), title.toLowerCase(), words.toLowerCase()];
    const s = h === t ? 12 : h.startsWith(t) ? 8 : h.includes(t) ? 6 : p.includes(t) ? 3 : w.includes(t) ? 1 : 0;
    if (!s) return 0;
    sum += s;
  }
  return heading === title ? sum + 3 : sum;
}

// The words around the first hit.
function part(words, terms) {
  const at = Math.max(0, ...terms.map((t) => words.toLowerCase().indexOf(t)));
  const from = at < 80 ? 0 : words.indexOf(" ", at - 60) + 1;
  return (from ? "… " : "") + words.slice(from, from + 150) + (words.length > from + 150 ? " …" : "");
}

function choose(i) {
  const items = [...list.querySelectorAll("[role=option]")];
  chosen = items.length ? (i + items.length) % items.length : -1;
  items.forEach((li, n) => li.setAttribute("aria-selected", String(n === chosen)));
  if (chosen >= 0) {
    items[chosen].scrollIntoView({ block: "nearest" });
    input.setAttribute("aria-activedescendant", items[chosen].id);
  } else input.removeAttribute("aria-activedescendant");
}

function close() {
  list.hidden = true;
  input.setAttribute("aria-expanded", "false");
  choose(-1);
}

function line(text) {
  const p = document.createElement("p");
  p.textContent = text;
  return p;
}

async function search() {
  const asked = input.value;
  const terms = asked.toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return close();
  const all = await load();
  if (asked !== input.value) return; // a later letter has its own answer
  list.replaceChildren();
  if (!all) list.append(line("The search needs the site to be served. Open it through a web server."));
  else {
    const hits = all
      .map((e) => [score(e, terms), e])
      .filter(([s]) => s)
      .sort((a, b) => b[0] - a[0])
      .slice(0, 12);
    if (!hits.length) list.append(line("Nothing found."));
    hits.forEach(([, [url, title, heading, words]], n) => {
      const li = document.createElement("li");
      li.id = `found-${n}`;
      li.setAttribute("role", "option");
      const a = document.createElement("a");
      a.href = `${up}/${url}`;
      a.tabIndex = -1;
      a.append(heading);
      const small = document.createElement("small");
      small.textContent = heading === title ? part(words, terms) : `${title}: ${part(words, terms)}`;
      a.append(small);
      li.append(a);
      list.append(li);
    });
  }
  list.hidden = false;
  input.setAttribute("aria-expanded", "true");
  chosen = -1;
}

input.addEventListener("input", search);
input.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    choose(e.key === "ArrowDown" ? chosen + 1 : chosen < 0 ? -1 : chosen - 1);
  } else if (e.key === "Enter" && !list.hidden) list.querySelectorAll("a")[Math.max(chosen, 0)]?.click();
  else if (e.key === "Escape") close();
});
document.querySelector(".find").addEventListener("focusout", (e) => {
  if (!e.currentTarget.contains(e.relatedTarget)) close();
});
document.addEventListener("click", (e) => {
  if (!e.target.closest(".find")) close();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !e.target.closest("input, textarea")) {
    e.preventDefault();
    input.focus();
  } else if (e.key === "Escape") show(false);
});
