// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The orb's page: shows what main.js says the assistant is doing. It draws a
// few times a second while nothing is going on, and not at all while nobody
// could see it.
"use strict";

const SLOW_MS = 110;                          // between drawings while it waits
const QUICK_MS = 20;                          // and while something is going on

const here = document.documentElement;
const canvas = document.getElementById("face");
const words = document.getElementById("words");
const list = document.getElementById("jobs");

let seen = { mood: "idle", words: "", wave: null, jobs: [] };
let face = null;
let waiting = 0;                              // the timer or frame that draws next
let framed = false;                           // which of the two it is

function begin() {
  try {
    face = new Face(canvas, matchMedia("(prefers-reduced-motion: reduce)").matches);
  } catch (e) {
    face = null;                              // the plain circle stays
    console.warn(String(e));
  }
}

function stop() {
  (framed ? cancelAnimationFrame : clearTimeout)(waiting);
  waiting = 0;
}

function draw(ms) {
  waiting = 0;
  if (!face || document.hidden || seen.mood === "rest") return;
  const settled = face.draw(ms, seen.mood, seen.wave);
  here.classList.add("drawn");
  const still = settled && (seen.mood === "idle" || seen.mood === "off");
  framed = false;
  waiting = setTimeout(() => { framed = true; waiting = requestAnimationFrame(draw); }, still ? SLOW_MS : QUICK_MS);
}

function drawNow() {
  stop();
  framed = true;
  waiting = requestAnimationFrame(draw);
}

function show(now) {
  const changed = now.mood !== seen.mood;
  seen = now;
  here.dataset.mood = now.mood;
  if (now.mood === "rest") return;            // whatever was there last stays, unseen
  words.textContent = now.words;
  words.hidden = !now.words;
  document.getElementById("orb").setAttribute("aria-label", now.words || "The assistant");
  list.replaceChildren(...now.jobs.map((j) => {
    const line = document.createElement("li");
    line.textContent = j.doing ? `${j.name} (${j.doing})` : j.name;
    line.classList.toggle("running", j.running);
    return line;
  }));
  list.hidden = !now.jobs.length;
  if (changed) drawNow();
}

canvas.addEventListener("webglcontextlost", (e) => {
  e.preventDefault();                         // so it can be given back
  stop();
  face = null;
  here.classList.remove("drawn");
});
canvas.addEventListener("webglcontextrestored", () => { begin(); drawNow(); });
document.addEventListener("visibilitychange", drawNow);

begin();
assistant.hear(show);
drawNow();
