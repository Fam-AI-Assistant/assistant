// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Draws a document: every kind of block one can be saved with (canvas.py), and
// its cards with the figures the program filled in. Everything goes in as
// plain text. A kind it doesn't know stops it, and then the document isn't
// said to have been drawn.
"use strict";

function part(kind, text, className) {
  const e = document.createElement(kind);
  e.textContent = text ?? "";
  if (className) e.className = className;
  return e;
}

function holding(kind, them, className) {
  const e = part(kind, "", className);
  e.append(...them);
  return e;
}

const listOf = (kind, items, className) => holding(kind, items.map((x) => part("li", x)), className);

// These two are several things in one line, so each gets its own.
const several = (b) => b.panel === "news" || (b.panel === "weather" && b.key === "week");

function card(b) {
  const c = part("article", "", b.none ? "none" : "");
  c.append(part("h3", b.label));
  if (several(b) && !b.none) c.append(listOf("ul", b.text.split("; ")));
  else c.append(part("p", b.text));
  if (b.old) c.append(part("p", `Out of date: ${b.old}`, "old"));
  if (b.when) c.append(part("small", b.when));
  return c;
}

function table(b) {
  const row = (kind, cells) => holding("tr", cells.map((c) => part(kind, c)));
  return holding("div", [holding("table", [holding("thead", [row("th", b.header)]),
    holding("tbody", b.rows.map((r) => row("td", r)))])], "wide");
}

// A diagram, with everything already in its place (canvas_draw.py).
const SVG = "http://www.w3.org/2000/svg";
function shape(kind, how, them = []) {
  const e = document.createElementNS(SVG, kind);
  for (const [k, v] of Object.entries(how)) e.setAttribute(k, v);
  if (typeof them === "string") e.textContent = them; else e.append(...them);
  return e;
}

function head([x, y], [fromX, fromY]) {       // an arrow's, pointing the way its last stretch goes
  const up = Math.sign(y - fromY);
  return shape("path", { class: "head", d: `M${x} ${y}l-4 ${-7 * up}h8z` });
}

function boxOf(b) {
  const middle = b.x + b.w / 2;
  const top = b.y + (b.h - 18 * b.lines.length - 16 * b.note.length) / 2;
  return shape("g", { class: b.tone }, [
    shape("rect", { x: b.x, y: b.y, width: b.w, height: b.h, rx: 8 }),
    ...b.lines.map((t, i) => shape("text", { x: middle, y: top + 18 * i + 13 }, t)),
    ...b.note.map((t, i) => shape("text", { class: "note", x: middle, y: top + 18 * b.lines.length + 16 * i + 12 }, t)),
  ]);
}

function diagram(b) {
  const d = b.narrow;                         // a panel beside the orb is about as wide as a phone
  const picture = shape("svg", { viewBox: `0 0 ${d.width} ${d.height}`, role: "img", "aria-label": b.words.join(". ") || "A diagram" }, [
    ...d.arrows.map((a) => shape("polyline", { points: a.points.map((p) => p.join()).join(" ") })),
    ...d.arrows.map((a) => head(a.points.at(-1), a.points.at(-2))),
    ...d.arrows.filter((a) => a.label).map((a) => shape("text", { class: "link", x: a.x, y: a.y }, a.label)),
    ...d.bands.map((n) => shape("text", { class: "band", x: n.x, y: n.y + 13 }, n.title)),
    ...d.boxes.map(boxOf),
  ]);
  return holding("figure", [picture, ...(d.also.length ? [listOf("ul", d.also)] : [])], "diagram");
}

const DRAWN = {
  heading: (b) => part("h2", b.text),
  paragraph: (b) => part("p", b.text),
  bullets: (b) => listOf("ul", b.items),
  steps: (b) => listOf("ol", b.items),
  numbered: (b) => holding("ol", b.items.map((x) => {
    const it = document.createElement("li");
    if (x.name) it.append(part("b", x.name));
    it.append(part("span", `${x.name && x.text ? " " : ""}${x.text}`));
    return it;
  })),
  checklist: (b) => holding("ul", b.items.map((x) => {
    const it = part("li", x.text, x.done ? "done" : "");
    it.setAttribute("aria-label", `${x.done ? "Done" : "Not done"}: ${x.text}`);
    return it;
  }), "checks"),
  table,
  card,
  diagram,
  section: (b) => holding("section", [...(b.title ? [part("h2", b.title)] : []), ...b.blocks.map(block)]),
};

function block(b) {
  if (!Object.hasOwn(DRAWN, b.type)) throw new Error(`no way to draw a ${b.type}`);
  return DRAWN[b.type](b);
}

function paperOf(now) {
  const all = now.blocks.map(block);
  if (now.asks.length) all.push(holding("section", [part("h2", "Waiting for your answer"), listOf("ol", now.asks)], "asks"));
  all.push(part("small", [now.source && `From ${now.source}`, now.when].filter(Boolean).join(". ")));
  return all;
}
