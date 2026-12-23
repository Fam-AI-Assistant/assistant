// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// What the assistant is doing, read from the small files it leaves for a
// screen (assistant/signals.py), as the few things the orb's page shows, and
// how far its install is (assistant/install_steps.py), as a card beside it.
// Also what the panels show (the document that's up, the last of the
// conversation, pictures, the plan's meters), how many jobs and messages the
// menu bar counts, and how the orb is set to look (assistant/looks.py).
// Any of them may be missing, half true or nonsense: then there's simply less
// to show.
"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");

const BIGGEST = 64 * 1024;                    // the small ones are never near this
const BIGGEST_PAPER = 1024 * 1024;            // nor a document this (canvas.py, CHARS_MOST)
const BIGGEST_SAID = 4 * 1024 * 1024;         // the last thirty lines, each as long as one may be
const MOODS = { idle: "", listening: "Listening", thinking: "Thinking", speaking: "Speaking" };
const DOING = { running: "", waiting: "waiting", paused: "paused" };      // the jobs worth a line, and what it adds
const MOST_JOBS = 3;
const MOST_NAME = 40;
const WAVE_FRESH_S = 0.4;                     // it's written fifteen times a second while there's sound
const WAVE_POINTS = 64;
const HEARD_BY_S = 1.5;                       // held this long, it's listening or it isn't going to
const BEAT_STALE_S = 150;                     // heartbeat.py's own limit for the program's beat

function text(file, biggest = BIGGEST) {
  try {
    return fs.statSync(file).size > biggest ? "" : fs.readFileSync(file, "utf8");
  } catch {
    return "";
  }
}

function json(file, biggest) {
  try {
    const got = JSON.parse(text(file, biggest));
    return got && typeof got === "object" ? got : {};
  } catch {
    return {};
  }
}

function alive(pid) {
  if (!Number.isInteger(pid) || pid <= 1) return false;
  try {
    process.kill(pid, 0);                     // 0 asks whether it's there; it sends nothing
    return true;
  } catch (e) {
    return e.code === "EPERM";
  }
}

// Whether the assistant's program is up. The beat is every half minute, so its
// number says sooner when it has gone.
function running(home, now) {
  const beat = json(path.join(home, "upkeep", "beats", "program.json"));
  return Number.isFinite(beat.at) && now - beat.at <= BEAT_STALE_S && alive(beat.pid);
}

function wave(state, now) {
  const { ts, samples } = json(path.join(state, "waveform.json"));
  if (!Number.isFinite(ts) || Math.abs(now - ts) > WAVE_FRESH_S || !Array.isArray(samples) || samples.length !== WAVE_POINTS) return null;
  return samples.map((s) => (Number.isFinite(s) ? Math.max(-1, Math.min(1, s / 32768)) : 0));
}

function jobs(state) {
  const { items } = json(path.join(state, "jobs.json"));
  const open = (Array.isArray(items) ? items : [])
    .filter((j) => j && typeof j.description === "string" && typeof j.status === "string"
      && Object.hasOwn(DOING, j.status));
  open.sort((a, b) => (b.status === "running") - (a.status === "running"));
  const lines = open.slice(0, MOST_JOBS).map((j) => ({
    name: j.description.slice(0, MOST_NAME), doing: DOING[j.status], running: j.status === "running" }));
  const more = open.length - lines.length;
  if (more > 0) lines[lines.length - 1] = { name: `and ${more + 1} more`, doing: "", running: false };
  return lines;
}

// Which of the orb's buttons would do anything, and whether it's muted.
const NOTHING = { stop: false, replay: false, mute: false, muted: false };
function controls(state) {
  const { voice, muted, stop, replay, asking } = json(path.join(state, "controls.json"));
  const can = { stop: stop === true, replay: replay === true, mute: voice === true, muted: muted === true };
  return { can, asking: asking === true };
}

// ---- the install, and a new name ------------------------------------------------------------

const RECORD_STALE_S = 60;                    // install_steps.py writes it every ten seconds at least
const MARKS = ["done", "now", "left"];
const AGAIN = { install: { do: "again", label: "Go on" }, rename: { do: "rename", label: "Try again" },
  setup: { do: "setup", label: "Try again" }, wake: { do: "wake", label: "Go on" } };
const SET_UP = { do: "setup", label: "Set it up" };
const CHECK = { do: "setup", label: "Go on" };        // to the last of setup, which comes after the start
const FRESH_S = 600;                          // how long the card says a repair is done
const A_DAY_S = 86400;                        // and one that's to be read whenever they're back ("read")
const words = (s, most) => (typeof s === "string" ? s.slice(0, most) : "");

// How far install_steps.py says it is, or null. Setup leaves one too, "setup",
// when its window is gone before it could say how it went (setup_window.py). One that says it's working
// with nobody behind it was cut off. `woke`: the Mac only just did, so
// everything is old and nothing is judged by that.
function install(home, now, woke = false) {
  const r = json(path.join(home, "orb", "install.json"));
  if (!Object.hasOwn(AGAIN, words(r.what, 10)) || !["working", "stopped", "done"].includes(r.state)) return null;
  const cut = r.state === "working" && (!alive(r.pid) || (!woke && !(Math.abs(now - r.at) <= RECORD_STALE_S)));
  const steps = (Array.isArray(r.steps) ? r.steps : []).slice(0, 8)
    .filter((s) => s && typeof s.name === "string" && MARKS.includes(s.state))
    .map((s) => ({ name: s.name.slice(0, 80), state: s.state }));
  return { go: words(r.go, 20), what: r.what, at: r.at, state: cut ? "stopped" : r.state, title: words(r.title, 100), steps,
    words: cut ? "" : words(r.words, 600), ask: cut ? "" : words(r.ask, 600), next: words(r.next, 10),
    trouble: cut ? "It was cut off before it was finished. Nothing is lost." : words(r.trouble, 700),
    amount: !cut && Number.isFinite(r.amount) ? Math.max(0, Math.min(1, r.amount)) : null };
}

// Whether the owner has been all the way through setup.
function setUp(home) {
  const { done } = json(path.join(home, "setup.json"));
  return Array.isArray(done) && done.includes("start");
}

// Whether the last check is done too, which only comes once it's been started.
function checked(home) {
  const { done } = json(path.join(home, "setup.json"));
  return Array.isArray(done) && done.includes("last check");
}

// The name the owner gave it in setup, if the orb hasn't got it, or "". Setup
// gives it to the orb itself at the end, so nothing is said before then.
function newName(home, name) {
  if (!setUp(home)) return "";
  const now = words(json(path.join(home, "household.json")).assistant, 60).trim();
  return now !== name ? now : "";
}

// What to type to set it up in Terminal, if its window won't. The folder is the one sealed inside the orb, never
// one a file names.
function setupLine(folder) {
  const home = os.homedir() + path.sep;
  const typed = (s) => (/^[\w@%+=:,./-]+$/.test(s) ? s : `'${s.replaceAll("'", "'\\''")}'`);
  return `cd ${folder.startsWith(home) ? `~/${typed(folder.slice(home.length))}` : typed(folder)} && ./setup.sh`;
}

// The card beside the orb, or null for none. `key` changes when there's
// something new to say, so a card that was closed comes back then. `button`
// is the only thing on it main.js would do. `closed`: the keys of those that
// were. One that only said it's done makes way for the next then, and so does
// a wake name, which goes on by itself for an hour.
function card({ home, name }, now = Date.now() / 1000, woke = false, closed = []) {
  const it = install(home, now, woke);
  const other = newName(home, name);
  const said = it && {
    working: () => true,
    stopped: () => it.what !== "rename" || other,
    done: () => (it.next === "check" ? !checked(home) : it.next === "read" ? now - it.at < A_DAY_S : null) ?? (
      !(it.next && setUp(home)) && (it.trouble || (it.what === "setup" && now - it.at < FRESH_S)
      || (it.what === "install" && (setUp(home) ? now - it.at < FRESH_S : !running(home, now))))),
  }[it.state]();
  if (said) {
    const key = `${it.go} ${it.state}`;
    if (!(it.state === "done" || it.what === "wake") || !other || !closed.includes(key)) return { ...it, key,
      close: it.state === "working" ? "Hide" : "Close",
      button: it.state === "stopped" ? AGAIN[it.what] : it.state !== "done" ? null
        : { setup: SET_UP, check: CHECK }[it.next] || null };
  }
  if (!other) return null;
  return { key: `name ${other}`, title: `It's called ${other} now`, steps: [], ask: "", trouble: "", amount: null,
    words: `The orb still says ${name}. Changing that builds it again, so macOS asks for this Mac's login password twice.`,
    close: "Later", button: { do: "rename", label: "Change it" } };
}

// `held`: how many seconds somebody has been holding the orb to talk, or null.
// `alert`: whether there's an alert beside the orb that nobody has closed.
// `woke`: whether the Mac only just did.
function look(home, name, held, now = Date.now() / 1000, alert = false, woke = false) {
  if (!running(home, now)) {
    const it = install(home, now, woke);
    const [mood, say] = !it || it.what !== "install" || (it.state === "done" && setUp(home)) ? ["off", `${name} isn't running`]
      : { working: ["thinking", "Being installed"], stopped: ["off", "The install stopped"], done: ["idle", "Ready to set up"] }[it.state];
    return { mood, words: say, wave: null, jobs: [], can: NOTHING };
  }
  const state = path.join(home, "state");
  const said = text(path.join(state, "voice_state")).trim();
  const mood = Object.hasOwn(MOODS, said) ? said : "idle";
  const { can, asking } = controls(state);
  let words = MOODS[mood];
  if (can.muted && asking) words = "Waiting for your yes or no";      // it was asked, and nobody could hear it
  else if (can.muted && mood === "idle") words = "Muted";
  if (held !== null && mood !== "listening") {
    if (!fs.existsSync(path.join(state, "talk_ready"))) words = "Holding to talk isn't on";
    else if (held > HEARD_BY_S && mood === "idle") words = "It isn't listening";
  }
  return { mood: alert && mood === "idle" ? "alert" : mood, words, wave: mood === "speaking" ? wave(state, now) : null,
    jobs: jobs(state), can };
}

// ---- the panels -----------------------------------------------------------------------------

const KEY = /^[0-9a-f]{32}:\d+:[\d.]+$/;       // the document, its version, and when it was sent (orb_controls.py)
const MOST_LINES = 30;

// The document that's up, as orb_controls.py laid it out for the page, or null.
function paper(home) {
  const d = json(path.join(home, "state", "document.json"), BIGGEST_PAPER);
  if (!KEY.test(words(d.key, 100)) || !words(d.go, 40) || !words(d.title, 200) || !Array.isArray(d.blocks)) return null;
  return { key: d.key, go: d.go, title: words(d.title, 200), source: words(d.source, 200), when: words(d.when, 80),
    blocks: d.blocks, asks: (Array.isArray(d.asks) ? d.asks : []).filter((q) => typeof q === "string") };
}

// The last lines said, oldest first, and what it's doing now.
function conversation(home, now = Date.now() / 1000) {
  const state = path.join(home, "state");
  const { entries } = json(path.join(state, "said.json"), BIGGEST_SAID);
  const lines = (Array.isArray(entries) ? entries : [])
    .filter((e) => e && typeof e.text === "string" && e.text && Number.isFinite(e.ts))
    .slice(-MOST_LINES).map((e) => ({ its: e.from_assistant === true, text: e.text, at: e.ts }));
  if (!running(home, now)) return { lines, doing: "" };
  const mood = text(path.join(state, "voice_state")).trim();
  return { lines, doing: controls(state).asking ? "Waiting for your answer" : Object.hasOwn(MOODS, mood) ? MOODS[mood] : "" };
}

const PICTURES_KEY = /^[0-9a-f]{16}$/;
const PICTURE = /^[0-9a-f]{24}$/;              // one picture's own name (pictures.py)
const INSIDE = /^[\w-]+(\/[\w-]+)*$/;        // a folder in the assistant's own, and nothing that climbs out of it
const PICTURES_KEPT_S = 86400;                // orb_controls.py has it too
const MOST_PICTURES = 12;

// The last pictures the assistant found, closed since or not, or null.
function pictures(home, now = Date.now() / 1000) {
  const state = path.join(home, "state");
  const d = json(path.join(state, "pictures.json"));
  if (!PICTURES_KEY.test(words(d.key, 100)) || !INSIDE.test(words(d.folder, 200)) || !Number.isFinite(d.at)) return null;
  if (now - d.at < -60 || now - d.at > PICTURES_KEPT_S) return null;
  const shown = (Array.isArray(d.shown) ? d.shown : []).filter((p) => p && PICTURE.test(words(p.id, 100))).slice(0, MOST_PICTURES)
    .map((p) => ({ id: p.id, title: words(p.title, 200), site: words(p.site, 100) }));
  if (!shown.length) return null;
  return { key: d.key, words: words(d.words, 200), folder: d.folder, shown,
    closed: json(path.join(state, "pictures_closed.json")).key === d.key };
}

const METERS = { five_hour: "Five hours", seven_day: "This week" };
const METERS_OLD_S = 900;                     // older than this, a reading isn't current (usage_meters.py, STALE_S)

// The plan's meters, or null. They're only left where the owner switched
// showing them on. One past its reset has started again from nothing.
function plan(home, now = Date.now() / 1000) {
  const d = json(path.join(home, "state", "plan_use.json"));
  const meters = Object.entries(METERS).filter(([k]) => d[k] && Number.isFinite(d[k].utilization)).map(([k, name]) => {
    const resets = Number.isFinite(d[k].resets_at) ? d[k].resets_at : 0;
    const over = resets > 0 && resets <= now;
    return { name, used: over ? 0 : Math.max(0, Math.round(d[k].utilization * 100)), resets: over ? 0 : resets };
  });
  if (!meters.length || !Number.isFinite(d.at)) return null;
  return { meters, at: d.at, old: now - d.at > METERS_OLD_S };
}

// What the menu bar counts: jobs by how they stand, and messages nobody has
// read. Null while the assistant isn't running, when the files are old.
function counts(home, now = Date.now() / 1000) {
  if (!running(home, now)) return null;
  const state = path.join(home, "state");
  const { items } = json(path.join(state, "jobs.json"));
  const { n } = json(path.join(state, "unread.json"));
  const of = (status) => (Array.isArray(items) ? items : []).filter((j) => j && j.status === status).length;
  return { working: of("running"), waiting: of("waiting"), paused: of("paused"), unread: Number.isInteger(n) && n > 0 ? n : 0 };
}

const USUAL = { color: 214, size: 100, clear: 0, speed: 100 };                      // looks.py says what each is
const LIMITS = { color: [90, 320], size: [80, 160], clear: [0, 70], speed: [25, 250] };

// Any of it, made to fit; what isn't a number is as usual.
function fit(looks) {
  return Object.fromEntries(Object.entries(LIMITS).map(([part, [low, high]]) =>
    [part, Number.isFinite(looks[part]) ? Math.round(Math.max(low, Math.min(high, looks[part]))) : USUAL[part]]));
}

const looks = (home) => fit(json(path.join(home, "orb", "looks.json")));

module.exports = { look, card, json, setUp, setupLine, running, paper, conversation, pictures, plan, counts, looks, fit, LIMITS, USUAL,
  NOTHING };
