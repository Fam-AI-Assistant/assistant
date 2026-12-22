// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// A panel's page: the document that's up (cards.js draws it), the conversation,
// pictures or the plan's meters, and a box to type in under all but the last.
// The way in between (preload.js) sees the clicks and the typing and passes them
// on; what's typed stays in the box until the assistant has it.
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
const BEFORE = { document: "the document before this one", pictures: "the pictures before these" };
let latest = null;                            // what it was last told
let drawn = "";                               // what's on the page, so it isn't drawn again for nothing
let trouble = "";
let big = 0;                                  // which picture is up by itself, counting from one

// What a reply is about: a line that was said, one of the pictures, or
// (`to` is null) whatever the panel itself is about.
function answering(to) {
  field.dataset.about = to ? to.about : latest.key ? `${latest.which}:${latest.key}` : "";
  about.hidden = !to;
  quote.textContent = to ? to.quote : "";
}

// Words already begun about something that isn't up any more stay about that,
// and the box says so.
function stillAbout(at) {
  const { which } = latest;
  field.dataset.about = at;
  if (about.hidden) quote.textContent = `About ${BEFORE[which]}`;
  else quote.textContent = quote.textContent.replace(/^About (?=picture)/, `From ${BEFORE[which]}, `);
  about.hidden = false;
}

const ofLine = (line) => ({ about: String(line.at), quote: `Replying to: ${line.text.slice(0, 160)}` });
const ofPicture = (n) => ({ about: `pictures:${latest.key}:${n}`, quote: `About picture ${n}: ${latest.shown[n - 1].title || "no title"}` });

function press(text, then, className) {
  const b = part("button", text, className);
  b.type = "button";
  b.addEventListener("click", then);
  return b;
}

const reply = (to) => press("Reply", () => { answering(to); field.focus(); }, "reply");

function talk(now) {
  const all = [];
  let day = "";
  for (const line of now.lines) {
    const then = new Date(line.at * 1000);
    const its = then.toDateString();
    if (its !== day) all.push(part("h2", its === new Date().toDateString() ? "Today" : then.toLocaleDateString("en-US", DAY), "day"));
    day = its;
    const foot = holding("small", [part("span", `${line.its ? now.name : "You"}, ${then.toLocaleTimeString("en-US", CLOCK)}`), reply(ofLine(line))]);
    all.push(holding("div", [part("p", line.text), foot], line.its ? "its" : "yours"));
  }
  return all.length ? all : [part("p", "Nothing has been said since it started.", "none")];
}

// The picture itself comes from the assistant's own folder, by way of main.js,
// which gives only the ones that are up. The title and the site are a website's
// words, so they're only ever text.
function picture(n, small) {
  const { id, title: its } = latest.shown[n - 1];
  const img = part("img");
  img.alt = its || `Picture ${n}`;
  img.setAttribute("src", `picture/${id}${small ? ".small" : ""}.jpg`);
  return img;
}

function under(n) {
  const { title: its, site } = latest.shown[n - 1];
  return holding("figcaption", [part("span", its || "No title"), holding("small", [part("span", site), reply(ofPicture(n))])]);
}

function gallery() {
  if (big) {
    return [press("All of them", () => enlarge(0), "all"), holding("figure", [picture(big, false), under(big)], "big")];
  }
  return [holding("div", latest.shown.map((_p, i) => {
    const open = press("", () => enlarge(i + 1), "open");
    open.setAttribute("aria-label", `Picture ${i + 1}, bigger`);
    open.append(picture(i + 1, true));
    return holding("figure", [open, under(i + 1)]);
  }), latest.shown.length > 1 ? "gallery" : "gallery one")];
}

function enlarge(n) {
  big = n;
  what.replaceChildren(...gallery());
  what.scrollTop = 0;
}

function when(at) {
  const then = new Date(at * 1000);
  const clock = then.toLocaleTimeString("en-US", CLOCK);
  return then.toDateString() === new Date().toDateString() ? clock : `${then.toLocaleDateString("en-US", { weekday: "long" })}, ${clock}`;
}

function meters(now) {
  const all = now.meters.map(({ name, used, resets }) => {
    const bar = part("progress", "", used >= 90 ? "full" : "");
    bar.max = 100;
    bar.value = Math.min(100, used);
    bar.setAttribute("aria-label", name);
    return holding("section", [holding("div", [part("h2", name), part("span", `${used}% used`)], "meter"), bar,
      part("small", resets ? `Starts again ${when(resets)}` : used ? "" : "Nothing used yet")]);
  });
  return [...all, part("p", now.old ? `This is from ${when(now.at)}. It hasn't been read since.` : `As of ${when(now.at)}`, "none")];
}

const TITLES = { document: (now) => now.title, conversation: (now) => `Talking with ${now.name}`,
  pictures: (now) => (now.words ? `Pictures: ${now.words}` : "Pictures"), usage: () => "The Claude plan" };
const DRAWS = { document: paperOf, conversation: talk, pictures: gallery, usage: meters };
const NEWS = { document: (now) => [now.key, now.go], conversation: (now) => [now.lines, new Date().toDateString()],
  pictures: (now) => now.key, usage: (now) => [now.meters, now.at, now.old, new Date().toDateString()] };

function foot() {
  const { which, running, name } = latest;
  field.placeholder = !running ? `${name} isn't running`
    : { document: "Reply about this", pictures: "Reply about these" }[which] || `Type to ${name}`;
  send.disabled = !running;
  doing.textContent = trouble || latest.doing;
  doing.hidden = !doing.textContent;
}

function show(now) {
  const { which } = now;
  const last = latest;
  const another = !last || last.key !== now.key;
  latest = now;
  here.style.fontSize = `${Math.round(13 * now.scale)}px`;
  here.dataset.which = which;                 // what there's no use for in it is left out (panel.css)
  title.textContent = TITLES[which](now);
  if (now.key && another) {
    big = 0;
    const same = last && which === "document" && last.key.split(":")[0] === now.key.split(":")[0];      // put up again
    if (last && !same && field.value.trim()) stillAbout(field.dataset.about);
    else answering(null);
  }
  foot();
  const its = JSON.stringify(NEWS[which](now));
  if (its === drawn) return;
  const atEnd = what.scrollHeight - what.scrollTop - what.clientHeight < NEAR_END;
  const was = what.scrollTop;
  drawn = "";                                 // until all of it is there
  what.replaceChildren(...DRAWS[which](now));
  drawn = its;
  if (which === "conversation") what.scrollTop = atEnd ? what.scrollHeight : was;
  else what.scrollTop = another ? 0 : was;
}

// How what was typed went: "sending", "sent" or "failed".
function went(how) {
  field.readOnly = how === "sending";
  trouble = how === "failed" ? NOT_SENT : "";
  if (how === "sent") {
    field.value = "";
    answering(null);
    if (latest.which === "conversation") what.scrollTop = what.scrollHeight;
  }
  foot();
}

// Words typed in a panel that went away before they were sent.
function back({ text, about: at, failed }) {
  field.value = field.value ? `${text}\n${field.value}` : text;
  const line = (latest.lines || []).find((l) => String(l.at) === at);
  if (line) answering(ofLine(line));
  if (latest.key && at.startsWith(`${latest.which}:`)) {
    const [, key, n] = at.split(":");
    if (key !== latest.key.split(":")[0]) stillAbout(at);
    else if (latest.which === "pictures" && latest.shown[n - 1]) answering(ofPicture(Number(n)));
  }
  if (failed) trouble = NOT_SENT;
  foot();
}

document.getElementById("drop").addEventListener("click", () => { answering(null); field.focus(); });
assistant.hear(show, went, back);
