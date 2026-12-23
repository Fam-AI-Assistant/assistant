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
let typed = "";                               // what was in its field or picked, for when the same question is drawn again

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

function picks(q, now) {
  const one = now.heard || (now.again && typed) || q.keep;
  return q.picks.map((p) => {
    const it = part("label", "", "pick");
    const dot = document.createElement("input");
    Object.assign(dot, { type: "radio", name: "pick", value: p.word, checked: p.word === one });
    const words = document.createElement("span");
    words.append(part("b", p.word), part("span", p.says));
    it.append(dot, words);
    if (!p.plays) return it;
    const line = part("div", "", "plays");
    const playing = now.playing === p.word;
    const b = playing ? button("Stop", "stop") : button("Listen", "play", "", p.word);
    b.setAttribute("aria-label", playing ? `Stop ${p.word}` : `Listen to ${p.word}`);
    line.append(it, b);
    return line;
  });
}

function field(q, now) {
  const f = document.createElement("input");
  const hidden = q.kind === "hidden";
  Object.assign(f, { id: "field", type: hidden ? "password" : "text", value: hidden ? "" : now.heard || (now.again ? typed : q.keep),
    autocomplete: "off", spellcheck: false });
  f.setAttribute("aria-labelledby", "ask");
  return f;
}

// A square code to scan, a row of 1s (dark) and 0s to a line. Dark on white
// whatever the window's colors, with the white edge a camera needs, and each
// square a whole number of the screen's own dots.
const EDGE = 4, ACROSS = 300;
function code(rows) {
  const e = document.createElement("canvas");
  const wide = rows.length + 2 * EDGE;
  const dots = Math.max(1, Math.floor(ACROSS * 2 / wide));
  Object.assign(e, { className: "code", width: wide * dots, height: wide * dots });
  e.setAttribute("role", "img");
  e.setAttribute("aria-label", "A square code for the phone's camera. It can't be read out: scan it with the assistant's app.");
  const pen = e.getContext("2d");
  pen.fillStyle = "#fff";
  pen.fillRect(0, 0, e.width, e.height);
  pen.fillStyle = "#000";
  rows.forEach((row, y) => [...row].forEach((dark, x) => {
    if (dark === "1") pen.fillRect((x + EDGE) * dots, (y + EDGE) * dots, dots, dots);
  }));
  return e;
}

function question(now) {
  const q = now.question;
  const ask = part("p", q.ask, "ask");
  ask.id = "ask";
  main.append(...q.about.map((t) => part("p", t)), ...(q.card.length ? card(q) : []), ask);
  if (q.picture?.length) main.append(code(q.picture));
  if (now.lines.length) {
    const lines = part("p", now.lines.join("\n\n"), "said");
    lines.setAttribute("role", "status");
    main.append(lines);
  }
  if (now.heard) main.append(part("p", `I heard \u201c${now.heard}\u201d. Go on if that's right, or change it.`, "small"));
  if (now.later) buttons.append(button(now.later, "later", "first"));
  if (q.say_it) buttons.append(button("Say it", "say"));
  if (q.kind === "yes or no") {
    // What Return would do is at the right, where Go on was: somebody clicking ahead says yes to nothing new.
    for (const word of q.keep === "no" ? ["yes", "no"] : ["no", "yes"]) buttons.append(button(capital(word), "answer", word === q.keep ? "main" : "", word));
  } else if (q.kind === "watch") {            // its picks are what else can be done meanwhile
    for (const p of q.picks) buttons.append(button(capital(p.word), "answer", "", p.word));
  } else if (q.picks.length === 1) {
    buttons.append(button(q.picks[0].word, "answer", "main", q.picks[0].word));
  } else {
    main.append(...(q.picks.length ? picks(q, now) : [field(q, now)]));
    if (q.kind === "hidden") main.append(part("p", `Leaving it empty ${q.keep_says || "skips it"}.`, "small"));
    else if (q.keep && q.keep_says && !q.picks.length) main.append(part("p", `Leaving it as it is ${q.keep_says}.`, "small"));
    const go = button("Go on", "answer", "main");
    go.id = "go";
    if (q.picks.length) {                     // one that has to be picked has none picked for them
      main.onchange = () => { go.disabled = !main.querySelector(":checked"); };
      main.onchange();
    }
    buttons.append(go);
  }
  if (now.playing) main.append(part("p", "The first one takes a few seconds to start.", "small"));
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
  listening: { draw: (now) => {
    const lines = part("p", now.words, "ask");
    lines.setAttribute("role", "status");
    main.append(lines, part("p", "It only fills in your answer: nothing is picked until you click Go on. What you say is "
      + "worked out on this Mac.", "small"));
    buttons.append(button("Stop", "stop"));
  } },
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
  const field = document.getElementById("field"), picked = main.querySelector("input[name=pick]:checked");
  if (field) typed = field.type === "password" ? "" : field.value;
  else if (picked) typed = picked.value;
  title.textContent = now.title || view.title || (now.step ? capital(now.step) : "Setup");
  at.textContent = now.at ? `${now.at} of ${now.of}` : "";
  main.onchange = null;
  main.replaceChildren(...(now.said.length ? [part("p", now.said.join("\n").trim(), "said")] : []));
  buttons.replaceChildren();
  view.draw(now);
  if (!now.again) main.scrollTop = now.view === "working" ? main.scrollHeight : 0;      // the same question stays where it was
  if (now.wrong || now.heard) (main.querySelector(".wrong") || main.querySelector("#field, :checked") || main).scrollIntoView({ block: "nearest" });
  const its = document.getElementById("field");
  if (its) its.select();
  (its || title).focus();                    // never a button: a key still held down would press it
}

assistant.hear(show);
