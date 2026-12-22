// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The install's card: shows what main.js says (state.js, card). All of it is
// put in as plain text. A click on a button is seen by the way in between
// (preload.js); nothing here can start anything.
"use strict";

const what = document.getElementById("what");
const foot = document.getElementById("foot");
let buttons = "";                             // which are there, so one being clicked isn't swapped for its twin

function part(kind, text, className) {
  const e = document.createElement(kind);
  e.textContent = text;
  if (className) e.className = className;
  return e;
}

function button(text, does, off) {
  const b = part("button", text);
  b.type = "button";
  b.disabled = off;
  b.dataset.do = does;
  return b;
}

function show(now) {
  const all = [part("h1", now.title)];
  if (now.steps.length) {
    const list = document.createElement("ol");
    list.append(...now.steps.map((s) => part("li", s.name, s.state)));
    all.push(list);
  }
  if (now.amount !== null) {
    const bar = document.createElement("progress");
    bar.max = 1;
    bar.value = now.amount;
    all.push(bar);
  }
  if (now.words) all.push(part("p", now.words));
  if (now.type) all.push(part("code", now.type));
  if (now.ask) all.push(part("p", now.ask, "ask"));
  if (now.trouble) all.push(part("p", now.trouble, "trouble"));
  what.replaceChildren(...all);
  const want = JSON.stringify([now.close, now.button, now.busy]);
  if (want === buttons) return;
  buttons = want;
  foot.replaceChildren(button(now.close, "close", false),
    ...(now.button ? [button(now.button.label, now.button.do, now.busy)] : []));
}

assistant.hear(show);
