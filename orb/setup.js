// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Setup's page: draws the screen setup_window.py says is up, always as plain
// text. It decides nothing. The way in between (preload.js) sees the click or
// the typing and passes it on; the next screen comes when setup says so.
"use strict";

const title = document.getElementById("title");
const at = document.getElementById("at");
const main = document.getElementById("main");
const buttons = document.getElementById("buttons");
let up = null;                                // the number of the screen that's drawn
let typed = "";                               // what was in its field, for when that didn't fit

function part(kind, text, className) {
  const e = document.createElement(kind);
  e.textContent = text;
  if (className) e.className = className;
  return e;
}

// `words`: the answer it gives. Without, it's what is typed or picked.
function button(text, what, className = "", words = null) {
  const b = part("button", text, className);
  b.type = "button";
  b.dataset.do = what;
  if (words !== null) b.dataset.words = words;
  return b;
}

const capital = (s) => s.charAt(0).toUpperCase() + s.slice(1);

function card(q) {
  const list = document.createElement("dl");
  for (const [label, text] of q.card) list.append(part("dt", label), part("dd", text));
  return q.title ? [part("p", q.title, "ask"), list] : [list];
}

function picks(q) {
  return q.picks.map((p) => {
    const it = part("label", "", "pick");
    const dot = document.createElement("input");
    Object.assign(dot, { type: "radio", name: "pick", value: p.word, checked: p.word === q.keep });
    const words = document.createElement("span");
    words.append(part("b", p.word), part("span", p.says));
    it.append(dot, words);
    return it;
  });
}

function field(q, wrong) {
  const f = document.createElement("input");
  const hidden = q.kind === "hidden";
  Object.assign(f, { id: "field", type: hidden ? "password" : "text", value: wrong && !hidden ? typed : q.keep,
    autocomplete: "off", spellcheck: false });
  f.setAttribute("aria-labelledby", "ask");
  return f;
}

function question(now) {
  const q = now.question;
  const ask = part("p", q.ask, "ask");
  ask.id = "ask";
  main.append(...q.about.map((t) => part("p", t)), ...(q.card.length ? card(q) : []), ask);
  if (now.later) buttons.append(button(now.later, "later", "first"));
  if (q.kind === "yes or no") {
    for (const word of ["no", "yes"]) buttons.append(button(capital(word), "answer", word === q.keep ? "main" : "", word));
  } else if (q.picks.length === 1) {
    buttons.append(button(q.picks[0].word, "answer", "main", q.picks[0].word));
  } else {
    main.append(...(q.picks.length ? picks(q) : [field(q, now.wrong)]));
    if (q.kind === "hidden") main.append(part("p", `Leaving it empty ${q.keep_says || "skips it"}.`, "small"));
    const go = button("Go on", "answer", "main");
    go.id = "go";
    if (q.picks.length) {                     // one that has to be picked has none picked for them
      main.onchange = () => { go.disabled = !main.querySelector(":checked"); };
      main.onchange();
    }
    buttons.append(go);
  }
  if (now.wrong) {
    const wrong = part("p", now.wrong, "wrong");
    wrong.setAttribute("role", "alert");
    main.append(wrong);
  }
}

function list(now) {
  const all = document.createElement("ul");
  for (const i of now.items) {
    const line = part("li", "", i.part ? "part" : "");
    const b = button(capital(i.name), "open", "", i.name);
    b.append(part("span", i.now));
    line.append(b);
    all.append(line);
  }
  main.append(part("p", "What would you like to change?"), all);
  buttons.append(button("Close", "close", now.go ? "first" : ""));
  if (now.go) buttons.append(button(now.go, "go", "main"));
}

const VIEWS = {
  asking: { draw: question },
  working: { draw: () => main.append(part("p", "One moment..."),
    part("p", "What's begun is finished even if you close this window.", "small")) },
  list: { title: "How it's set up", draw: list },
  over: { draw: (now) => {
    main.append(part("p", now.words));
    buttons.append(button("Change something", "list", "first"), button("Close", "close", "main"));
  } },
  trouble: { title: "That didn't work", draw: (now) => {
    main.append(part("p", now.words, "wrong"));
    buttons.append(button("Close", "close", "first"));
    if (now.may.includes("list")) buttons.append(button("What's set up", "list"));
    buttons.append(button("Try again", "again", "main"));
  } },
  stopped: { title: "Setup stopped", draw: (now) => {
    main.append(part("p", "What's finished is kept. If it stops again, open Terminal (in Applications, Utilities) and type this. "
      + "It asks the same questions there."), part("code", now.typed));
    buttons.append(button("Close", "close", "first"), button("Try again", "again", "main"));
  } },
};

function show(now) {
  if (now.n === up || !Object.hasOwn(VIEWS, now.view)) return;      // the same screen again: what's typed stays
  up = now.n;
  const view = VIEWS[now.view];
  const before = document.getElementById("field");
  typed = before ? before.value : "";
  title.textContent = now.title || view.title || (now.step ? capital(now.step) : "Setup");
  at.textContent = now.at ? `${now.at} of ${now.of}` : "";
  main.onchange = null;
  main.replaceChildren(...(now.said.length ? [part("p", now.said.join("\n").trim(), "said")] : []));
  buttons.replaceChildren();
  view.draw(now);
  main.scrollTop = now.view === "working" ? main.scrollHeight : 0;
  const its = document.getElementById("field");
  if (its) its.select();
  (its || title).focus();                    // never a button: a key still held down would press it
}

assistant.hear(show);
