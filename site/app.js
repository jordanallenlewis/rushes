"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Copy buttons
  const copy = (btn, text) => {
    const done = () => { const o = btn.textContent; btn.textContent = "Copied"; setTimeout(() => (btn.textContent = o), 1400); };
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(done, () => {});
  };
  document.querySelectorAll(".copy-inline").forEach((b) => b.addEventListener("click", () => copy(b, b.dataset.copy)));
  document.querySelectorAll(".code .copy").forEach((b) => b.addEventListener("click", () => {
    copy(b, b.parentElement.innerText.replace(/^Copy\n?/, "").replace(/^\s*#.*\n/gm, ""));
  }));

  // Install tabs
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  tabs.forEach((t) => t.addEventListener("click", () => {
    tabs.forEach((x) => {
      const on = x === t;
      x.classList.toggle("on", on); x.setAttribute("aria-selected", on);
      const p = $(x.getAttribute("aria-controls")); p.hidden = !on; p.classList.toggle("on", on);
    });
  }));

  // Play both
  $("both").addEventListener("click", () => { $("vb").play(); $("va").play(); });

  // The example (section #see): everything comes from assets/example/example.json, written by scripts/make_site_example.py.
  const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
  fetch("assets/example/example.json").then((r) => r.json()).then((x) => {
    const P = "assets/example/";
    const vid = (id, v) => { if (!v) return; const e = $(id); e.src = P + v.video; e.poster = P + v.poster; };
    vid("vb", x.before); vid("va", x.after);
    if (!x.before) { $("vb").closest("figure").hidden = true; $("both").hidden = true; }
    $("ex-bsec").textContent = x.before ? Math.round(x.before.seconds) + " s" : "";
    $("ex-asec").textContent = x.after.seconds ? Math.round(x.after.seconds) + " s" : "";
    if (x.youtube) { const y = $("ex-yt"); y.href = x.youtube; y.hidden = false; y.rel = "noopener"; }
    if (x.gates && x.gates.total) {
      const g = $("ex-gates"); g.hidden = false;
      g.firstElementChild.nextSibling.textContent = `${x.gates.passed}/${x.gates.total} checks passed`;
      if (x.gates.passed !== x.gates.total) g.className = "status";
    }
    $("ex-credit").textContent = [x.clip, x.credit].filter(Boolean).join(" · ");
    const tg = $("ex-thumbs");
    x.thumbnails.forEach((t, i) => {
      const f = el("figure"), im = el("img"); im.src = P + t.large; im.alt = `Thumbnail ${t.rank}: ${t.text}`; im.loading = "lazy";
      im.width = 1280; im.height = 720; f.append(im);
      const c = el("figcaption"); c.append(el("span", `#${t.rank} · ${t.text}`), el("span", `score ${t.score}`)); f.append(c);
      const fd = el("div", null, "feed"), fi = el("img"); fi.src = P + t.feed; fi.alt = ""; fi.width = 160; fi.height = 90; fi.loading = "lazy";
      fd.append(fi, el("span", "at feed size, 320 px")); f.append(fd);
      tg.append(f);
    });
    x.titles.forEach((t) => { const li = el("li", t.title); li.append(el("small", `score ${t.score}`)); $("ex-titles").append(li); });
    $("ex-cap").textContent = (x.captions.excerpt || []).join("\n\n");
    ["srt", "vtt"].forEach((k) => { const a = $("ex-" + k); if (x.captions[k]) a.href = P + x.captions[k]; else a.hidden = true; });
    $("ex-desc").textContent = x.description;
    if (x.shorts.length) {
      $("ex-shorts-wrap").hidden = false;
      x.shorts.forEach((s) => {
        const f = el("figure"), v = el("video"); v.controls = true; v.preload = "none"; v.playsInline = true; v.src = P + s.video; v.poster = P + s.poster;
        v.setAttribute("aria-label", s.title); v.width = 540; v.height = 960; f.append(v, el("figcaption", `${s.title} · ${Math.round(s.seconds)} s`));
        $("ex-shorts").append(f);
      });
    }
  }).catch(() => {});

  // Replay of a recorded run
  const LABEL = {
    ingest: "Reading the take", analyze: "Looking at the picture", transcribe: "Transcribing the speech",
    retakes: "Finding retakes and fillers", plan: "Planning chapters", cut: "Cutting on word boundaries",
    scan: "Scanning for secrets", broll: "Placing B-roll", cards: "Capturing cards", layout: "Planning the layout",
    moves: "Planning camera moves", picture: "Planning the look", audio: "Cleaning and levelling the sound",
    matte: "Subject matte", skin: "Skin evening", bokeh: "Background blur", camoverlay: "Camera overlay", sfx: "Sound effects",
    graphics: "Designing cards", chapterstrip: "Chapter strip", captions: "Writing captions",
    render: "Rendering the master", qa: "Checking the result", package: "Writing the title and description",
    thumbnails: "Making thumbnails", shorts: "Cutting a vertical short",
  };
  const TRIGGER = { Cuts: "cut", Sound: "audio", Captions: "captions", Package: "package" };
  let R, speed = 2, t = 0, raf = 0, last = 0, playing = false, shown = new Set();
  const fmt = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s) % 60).padStart(2, "0")}`;

  function build() {
    const ph = $("phases"); ph.textContent = "";
    R.phases.forEach((name) => {
      const list = R.stages.filter((s) => s.phase === name);
      const d = document.createElement("div"); d.className = "phase"; d.dataset.p = name;
      d.innerHTML = `<div class="label"><b></b><span></span></div><div class="bar" aria-hidden="true"></div>`;
      d.querySelector("b").textContent = name;
      const bar = d.querySelector(".bar");
      list.forEach((s) => { const e = document.createElement("span"); e.dataset.s = s.name; if (s.off) e.className = "off"; bar.append(e); });
      ph.append(d);
    });
    $("stagelist").textContent = "";
    R.stages.slice().sort((a, b) => a.start - b.start).forEach((s) => {
      const r = document.createElement("div"); r.dataset.s = s.name;
      r.innerHTML = "<span></span><span></span>"; r.children[0].textContent = s.name + (s.off ? " (off)" : "");
      $("stagelist").append(r);
    });
    const groups = ["Cuts", "Sound", "Captions", "Package", "Checks"];
    const dc = $("decisions"); dc.textContent = "";
    groups.forEach((g) => {
      const b = document.createElement("div"); b.className = "dgroup"; b.dataset.g = g;
      b.innerHTML = `<h3><span></span><span></span></h3><ul></ul>`;
      b.querySelector("h3 span").textContent = g;
      dc.append(b);
    });
    $("compute").textContent = `Recorded on a ${R.machine}. ${R.clip}, profile ${R.profile}.`;
  }

  function addDecision(g, title, why) {
    const li = document.createElement("li"); li.textContent = title;
    if (why) { const s = document.createElement("small"); s.textContent = why; li.append(s); }
    document.querySelector(`.dgroup[data-g="${g}"] ul`).append(li);
  }

  function render() {
    let current = null, doneCount = 0;
    const phaseDone = {};
    R.stages.forEach((s) => {
      const state = t >= s.end ? "ok" : t >= s.start ? "run" : "";
      if (state === "ok") doneCount++;
      document.querySelectorAll(`[data-s="${s.name}"]`).forEach((e) => {
        if (e.tagName === "SPAN") { e.classList.toggle("ok", state === "ok"); e.classList.toggle("go", state === "run" && !s.off); }
        if (e.tagName === "DIV") { e.className = state; e.children[1].textContent = state === "ok" ? (s.end - s.start).toFixed(1) + " s" : ""; }
      });
      if (state === "run" && !s.off && (!current || s.end - s.start > current.end - current.start)) current = s;
    });
    document.querySelectorAll(".phase").forEach((p) => {
      const list = R.stages.filter((s) => s.phase === p.dataset.p);
      const n = list.filter((s) => t >= s.end).length, active = list.some((s) => t >= s.start && t < s.end);
      p.classList.toggle("active", active); p.querySelector(".label span").textContent = `${n} of ${list.length}`;
    });
    const fin = t >= R.total_s;
    $("clock").textContent = `${fmt(Math.min(t, R.total_s))} / ${fmt(R.total_s)}`;
    $("hl").textContent = fin ? `Done: ${R.source_s} s in, ${R.result_s} s out` : current ? LABEL[current.name] || current.name : t > 0 ? "Working" : "Ready to replay";
    const st = $("st"); st.className = "status " + (fin ? "done" : t > 0 ? "running" : "");
    $("stt").textContent = fin ? `Done · ${R.gates.passed} of ${R.gates.total} checks passed` : t > 0 ? "Running" : "Ready";
    const end = (n) => (R.stages.find((s) => s.name === n) || { end: 0 }).end;
    Object.entries(TRIGGER).forEach(([g, stg]) => {
      if (t >= end(stg) && !shown.has(g)) {
        shown.add(g);
        R.decisions.filter((d) => d.group === g).forEach((d) => addDecision(g, d.title, d.why));
      }
    });
    if (t >= end("qa") && !shown.has("Checks")) {
      shown.add("Checks"); addDecision("Checks", `${R.gates.passed} of ${R.gates.total} gates passed`, "Loudness, true peak, A/V sync, black frames, pauses, captions, platform limits");
    }
    document.querySelectorAll(".dgroup").forEach((b) => {
      const n = b.querySelectorAll("li").length; b.querySelectorAll("h3 span")[1].textContent = n ? String(n) : "";
      if (!n && !b.querySelector(".empty")) { const e = document.createElement("div"); e.className = "empty"; e.textContent = "Waiting for this stage"; b.append(e); }
      if (n) b.querySelector(".empty")?.remove();
    });
    return fin;
  }

  function reset() {
    t = 0; shown = new Set();
    document.querySelectorAll(".dgroup ul").forEach((u) => (u.textContent = ""));
    document.querySelectorAll(".dgroup .empty").forEach((e) => e.remove());
  }
  function tick(now) {
    t += ((now - last) / 1000) * speed; last = now;
    if (render()) { playing = false; $("play").textContent = "Replay"; return; }
    raf = requestAnimationFrame(tick);
  }
  function play() {
    cancelAnimationFrame(raf); reset(); playing = true; $("play").textContent = "Restart";
    last = performance.now(); raf = requestAnimationFrame(tick);
  }
  function showFinal() { t = R.total_s + 1; render(); $("live").textContent = $("hl").textContent; }

  fetch("assets/replay/replay.json").then((r) => r.json()).then((d) => {
    R = d; build(); reset(); render();
    $("play").addEventListener("click", play);
    document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => {
      speed = +b.dataset.s; document.querySelectorAll(".seg button").forEach((x) => x.classList.toggle("on", x === b));
    }));
    if (reduce) { showFinal(); return; }
    new IntersectionObserver((es, o) => { if (es[0].isIntersecting) { o.disconnect(); play(); } }, { threshold: 0.45 }).observe($("run"));
  }).catch(() => { $("hl").textContent = "The recorded run could not be loaded."; });
})();
