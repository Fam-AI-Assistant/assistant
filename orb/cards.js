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
