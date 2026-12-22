// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The alerts' page: shows what main.js says is open. What an alert says is
// always put in as plain text. Closing one is a click the way in between sees
// (preload.js); the card goes when main.js says so.
"use strict";

const cards = document.getElementById("cards");

function part(kind, text, className) {
  const e = document.createElement(kind);
  e.textContent = text;
  if (className) e.className = className;
  return e;
}

function button(text, ids) {
  const b = part("button", text);
  b.type = "button";
  b.dataset.close = ids.join(" ");
  return b;
}

function when(at) {
  const then = new Date(at * 1000);
  const clock = { hour: "numeric", minute: "2-digit" };
  const today = then.toDateString() === new Date().toDateString();
  return then.toLocaleString("en-US", today ? clock : { weekday: "long", ...clock });
}

function card(a) {
  const c = document.createElement("article");
  c.dataset.alert = a.id;
  c.dataset.go = a.go;
  c.classList.toggle("gentle", a.gentle);
  c.append(part("h1", a.title), part("p", a.text));
  if (a.security) {
    c.append(part("p", "Closing this doesn't clear it: it stays on the owner's list of alerts.", "also"));
  }
  const end = document.createElement("footer");
  end.append(part("time", when(a.at)), button("Close", [a.id]));
  c.append(end);
  return c;
}

function show(alerts) {
  cards.replaceChildren(...alerts.map(card));
  if (alerts.length > 1) {
    const all = button("Close all", alerts.map((a) => a.id));
    all.id = "all";
    cards.prepend(all);
  }
  if (alerts.length) cards.firstElementChild.scrollIntoView();       // the newest is on top
}

assistant.hear(show);
