// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// A panel's page: the document that's up (cards.js draws it), or the
// conversation, and a box to type in. The way in between (preload.js) sees the
// clicks and the typing and passes them on; what's typed stays in the box until
// the assistant has it.
"use strict";

const here = document.documentElement;
const title = document.getElementById("title");
const what = document.getElementById("what");
const doing = document.getElementById("doing");
const about = document.getElementById("about");
const quote = document.getElementById("quote");
const field = document.getElementById("field");
const send = document.getElementById("send");

const DAY = { weekday: "long", month: "long", day: "numeric" };
const CLOCK = { hour: "numeric", minute: "2-digit" };
const NEAR_END = 40;                          // this close to the end, it stays at the end
const NOT_SENT = "That didn't reach it. Your words are still here; try again in a moment.";
let latest = null;                            // what it was last told
let drawn = "";                               // what's on the page, so it isn't drawn again for nothing
let trouble = "";

function answering(line) {
  field.dataset.about = line ? String(line.at) : "";
  about.hidden = !line;
  quote.textContent = line ? `Replying to: ${line.text.slice(0, 160)}` : "";
}

function reply(line) {
  const b = part("button", "Reply", "reply");
  b.type = "button";
  b.addEventListener("click", () => { answering(line); field.focus(); });
  return b;
}

function talk(now) {
  const all = [];
  let day = "";
  for (const line of now.lines) {
    const then = new Date(line.at * 1000);
    const its = then.toDateString();
    if (its !== day) all.push(part("h2", its === new Date().toDateString() ? "Today" : then.toLocaleDateString("en-US", DAY), "day"));
    day = its;
    const foot = holding("small", [part("span", `${line.its ? now.name : "You"}, ${then.toLocaleTimeString("en-US", CLOCK)}`), reply(line)]);
    all.push(holding("div", [part("p", line.text), foot], line.its ? "its" : "yours"));
  }
  return all.length ? all : [part("p", "Nothing has been said since it started.", "none")];
}

function foot() {
  const { which, running, name } = latest;
  field.placeholder = !running ? `${name} isn't running` : which === "document" ? "Reply about this" : `Type to ${name}`;
  send.disabled = !running;
  doing.textContent = trouble || latest.doing;
  doing.hidden = !doing.textContent;
}

function show(now) {
  const paper = now.which === "document";
  const another = !latest || latest.key !== now.key;
  latest = now;
  here.style.fontSize = `${Math.round(13 * now.scale)}px`;
  title.textContent = paper ? now.title : `Talking with ${now.name}`;
  if (paper) field.dataset.about = `document:${now.key}`;
  foot();
  const its = JSON.stringify(paper ? [now.key, now.go] : [now.lines, new Date().toDateString()]);
  if (its === drawn) return;
  const atEnd = what.scrollHeight - what.scrollTop - what.clientHeight < NEAR_END;
  const was = what.scrollTop;
  drawn = "";                                 // until all of it is there
  what.replaceChildren(...(paper ? paperOf(now) : talk(now)));
  drawn = its;
  if (paper) what.scrollTop = another ? 0 : was;
  else what.scrollTop = atEnd ? what.scrollHeight : was;
}

// How what was typed went: "sending", "sent" or "failed".
function went(how) {
  field.readOnly = how === "sending";
  trouble = how === "failed" ? NOT_SENT : "";
  if (how === "sent") {
    field.value = "";
    if (latest.which !== "document") {
      answering(null);
      what.scrollTop = what.scrollHeight;
    }
  }
  foot();
}

// Words typed in a panel that went away before they were sent.
function back({ text, about: at, failed }) {
  field.value = field.value ? `${text}\n${field.value}` : text;
  const line = (latest.lines || []).find((l) => String(l.at) === at);
  if (line) answering(line);
  if (failed) trouble = NOT_SENT;
  foot();
}

document.getElementById("drop").addEventListener("click", () => { answering(null); field.focus(); });
assistant.hear(show, went, back);
