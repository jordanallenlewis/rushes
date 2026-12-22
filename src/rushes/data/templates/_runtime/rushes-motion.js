// Rushes motion runtime (Apache-2.0). Copied next to every graphics template when it renders.
//
// Reads window.RUSHES_VARS (vars.js, written by the graphics engine): the template's parameters, its motion block
// from params.json, duration, fps, scale (frame height / 1080) and colours. Fills [data-var] elements, then moves
// every [data-part] element as a function of time only (HyperFrames seeks each frame on its own, "hf-seek"):
//
//   arrival  grouped entry: the surface and text start together (already settled on an opening title), so a card
//            is never presented as an empty box; each part travels from below by its weight's share, eased power4.out, its blur
//            falling from the peak (10 px text, up to 20 px surfaces) to 0.
//   exit     the mirror, on the shared wrapper ([data-exit]) so the parts leave as one group: every part settled,
//            the wrapper moves the heavy travel onward in the same direction with power4.in over exit.duration, its
//            blur rising to the text peak. The clip's last frame is mid-exit (near peak velocity); the cut to the
//            picture after it is the end of the clip. No opacity tween: blur and opacity on one element break
//            headless compositing. A clip that is the last picture of the video (V.endSettled) never exits: nothing
//            follows it but a held copy of its final frame, so it holds, settled and sharp, to that frame.
(function () {
  "use strict";
  var V = window.RUSHES_VARS || {};
  var M = V.motion || {};
  var EASES = {
    "power4.out": function (x) { return 1 - Math.pow(1 - x, 4); },
    "power4.in": function (x) { return x * x * x * x; },
    "expo.out": function (x) { return x >= 1 ? 1 : 1 - Math.pow(2, -10 * x); },
  };
  var clamp = function (x) { return x < 0 ? 0 : x > 1 ? 1 : x; };
  var root = document.documentElement;
  var scale = Number(V.scale) || 1;
  root.style.setProperty("--s", String(scale));
  ["text", "surface", "accent"].forEach(function (k) {
    if (V.colors && V.colors[k]) root.style.setProperty("--" + k, V.colors[k]);
  });

  // A [data-split="<weight>"] parameter becomes one span per word ([data-word], a part of that weight), laid out
  // once in its final place: a word that has not arrived is hidden, never absent, so the line never re-centres as
  // it fills. The word at V.accent carries the class "accent".
  var type = V.typography || V;
  var wordCount = 0;
  var grouped = [];
  function split(el, s, weight) {
    el.textContent = "";
    s.split(/\s+/).filter(Boolean).forEach(function (w, i) {
      if (i) el.appendChild(document.createTextNode(" "));
      var span = document.createElement("span");
      span.textContent = w;
      span.setAttribute("data-part", weight || "light");
      var index = wordCount++;
      span.setAttribute("data-word", String(index));
      span.style.display = "inline-block";
      if (String(index) === String(type.accent)) {
        span.className = "accent";
        span.style.color = "var(--accent)";
      }
      el.appendChild(span);
    });
  }

  Array.prototype.forEach.call(document.querySelectorAll("[data-var]"), function (el) {
    var v = V[el.getAttribute("data-var")];
    var s = v === undefined || v === null ? "" : String(v);
    el.textContent = s;
    if (!s) el.setAttribute("data-empty", "1");
    else if (V.typography) {
      // The word spans own the motion. Moving their line as well would displace the final slots.
      el.parentElement.removeAttribute("data-part");
      split(el, s, "light");
      grouped.push(el.parentElement); // the line (.title, .subtitle): it is what clips
    }
    else if (el.hasAttribute("data-split")) split(el, s, el.getAttribute("data-split"));
  });

  // Spoken onsets (V.onsets, seconds from the clip's first frame, one per word): each word arrives at its own, the
  // parts marked [data-onset="first"] (the plate) with the first word. V.entrance: "words" (default), "line" (every
  // word at the first onset) or "none" (settled from the first frame).
  var onsets = String(V.onsets === undefined || V.onsets === null ? "" : V.onsets)
    .split(",").filter(function (x) { return x.trim() !== ""; }).map(Number);
  var entrance = type.entrance || "words";
  if (V.typography) {
    // Untimed copy gets up to five groups across all lines, with time to settle before the exit.
    var available = V.duration - M.exit.duration - 0.3;
    var groups = Math.max(1, Math.min(5, Math.floor(available / 0.1) + 1));
    for (var i = 0; i < wordCount; i++) onsets.push(Math.floor(i / Math.ceil(wordCount / groups)) / 10);
  }
  function onsetOf(el) {
    if (!onsets.length) return null;
    if (el.hasAttribute("data-word")) {
      if (entrance === "line") return onsets[0];
      return onsets[Math.min(Number(el.getAttribute("data-word")) || 0, onsets.length - 1)];
    }
    return el.getAttribute("data-onset") === "first" ? onsets[0] : null;
  }

  var duration = Number(V.duration) || 1;
  var arrive = M.arrive || {};
  var exit = M.exit || {};
  var weights = M.weights || {};
  var blur = M.blur || {};
  var unit = 1080 * scale; // travel is a share of the frame height
  var dir = arrive.from === "above" ? -1 : 1; // from below: starts lower (+y) and moves up
  var easeIn = EASES[arrive.ease] || EASES["power4.out"];
  var easeOut = EASES[exit.ease] || EASES["power4.in"];
  var parts = [];
  var scrim = V.scrim && document.querySelector("[data-scrim]");
  var t = scrim ? V.scrim : Number(arrive.delay) || 0;
  Array.prototype.forEach.call(document.querySelectorAll("[data-part]"), function (el) {
    var holder = el.querySelector("[data-var]") || (el.hasAttribute("data-var") ? el : null);
    if (holder && holder.getAttribute("data-empty")) { el.style.visibility = "hidden"; return; }
    var w = weights[el.getAttribute("data-part")] || weights.normal || { travel: 0.04, duration: 0.15 };
    if (V.typography && el.hasAttribute("data-word")) w = { travel: 0.015, duration: 0.3 };
    var on = onsetOf(el);
    var start = V.startSettled || entrance === "none" ? -Number(w.duration) : on !== null ? on : t;
    var peak = el.hasAttribute("data-surface") ? Number(blur.surface) || 0 : Number(blur.text) || 0;
    // a spoken word sharpens on a gentler curve than it rises: (1 - x)^2, half its blur gone a third of the way in
    var focus = el.hasAttribute("data-word");
    if (V.typography && focus) peak = 6;
    parts.push({ el: el, start: start, dur: Number(w.duration), travel: Number(w.travel) * unit, peak: peak, focus: focus });
  });
  var exitDur = Number(exit.duration) || 0.3;
  var exitAt = V.endSettled ? Infinity : duration - exitDur;
  var group = document.querySelector("[data-exit]");
  var groupBase = ""; // the wrapper carries no transform of its own (templates centre it with flex)
  var groupTravel = Number((weights.heavy || weights.normal || { travel: 0.065 }).travel) * unit;
  var groupPeak = Number(blur.text) || 0;

  function place(el, base, y, b) {
    el.style.transform = base + "translate3d(0," + y.toFixed(3) + "px,0)";
    el.style.filter = b > 0.01 ? "blur(" + (b * scale).toFixed(3) + "px)" : "none";
  }

  function renderAt(time) {
    // A rising, blurred word reaches past its line box, so a line that fits is not clipped at all; only copy too long
    // for the card keeps its ellipsis (clipped sideways). Measured per frame: the font may load after this script.
    grouped.forEach(function (line) {
      line.style.minWidth = "0";
      line.style.overflow = line.scrollWidth > line.clientWidth ? "clip visible" : "visible";
    });
    if (scrim) scrim.style.opacity = V.startSettled ? "1" : String(1 - Math.pow(1 - clamp(time / V.scrim), 3));
    var exiting = time >= exitAt;
    var q = exiting ? easeOut(clamp((time - exitAt) / exitDur)) : 0;
    if (group) place(group, groupBase, exiting ? -dir * groupTravel * q : 0, exiting ? groupPeak * q : 0);
    parts.forEach(function (p) {
      if (time < p.start || time >= duration) {
        p.el.style.visibility = "hidden";
        return;
      }
      p.el.style.visibility = "visible";
      if (exiting && group) {
        place(p.el, "", 0, 0); // settled: the wrapper carries the exit
      } else if (exiting) {
        place(p.el, "", -dir * groupTravel * q, p.peak * q);
      } else {
        var x = clamp((time - p.start) / p.dur);
        var e = easeIn(x);
        place(p.el, "", dir * p.travel * (1 - e), p.peak * (p.focus ? (1 - x) * (1 - x) : 1 - e));
      }
    });
  }
  window.addEventListener("hf-seek", function (ev) { renderAt(ev.detail.time); });
  window.__rushesRenderAt = renderAt;
  renderAt(0);
})();
