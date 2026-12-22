// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The page for how the orb looks (looks.html). It only shows where each slider
// is; the way in between (preload.js) sees them move and passes it on.
"use strict";

const COLORS = { lime: 95, green: 140, teal: 175, blue: 214, violet: 265, pink: 315 };      // looks.py has the same
const PARTS = ["color", "size", "clear", "speed"];
const by = (id) => document.getElementById(id);

const nearest = (color) => Object.keys(COLORS).reduce((a, b) => (Math.abs(COLORS[b] - color) < Math.abs(COLORS[a] - color) ? b : a));

function say(part) {
  const n = Number(by(part).value);
  const text = part === "color" ? nearest(n) : part === "clear" && !n ? "not at all" : `${n}%`;
  by(`${part}-is`).textContent = text;
  by(part).setAttribute("aria-valuetext", text);
}

function show(now) {
  document.documentElement.style.fontSize = `${Math.round(13 * now.scale)}px`;
  for (const part of PARTS) {
    by(part).value = String(now.looks[part]);
    say(part);
  }
  by("back").disabled = !now.changed;
  by("usual").disabled = now.usual;
  const trouble = now.trouble || (now.running ? "" : `The orb is gray while ${now.name} isn't running, so its color doesn't show.`);
  by("trouble").textContent = trouble;
  by("trouble").hidden = !trouble;
}

for (const part of PARTS) by(part).addEventListener("input", () => say(part));
assistant.hear(show);
