// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The orb's window: a small see-through one that floats over everything else.
//
// It's only the screen. The assistant is a program of its own (assistant/
// main.py), so quitting the orb, or the orb breaking, stops nothing else, and
// the orb itself asks macOS for nothing: it has no microphone. Holding it to
// talk only leaves the assistant a note that it's held (talk.json, which
// click_talk.py reads); the assistant does the listening.
//
//   - It loads its own pages from the sealed archive it was built with, and
//     nothing from anywhere else: no web address, no file, no other page.
//   - Clicks on its empty parts go to whatever is behind it.
//   - It's kept on a screen when one is unplugged or changes size, and put
//     back where it was left the next time it opens.
//   - If its drawing dies or hangs, it's loaded again. The note that it's held
//     is renewed by the page itself, so then the microphone shuts on its own.
//   - What it shows (state.js) is looked at a few times a second, and not at
//     all while the screen is locked, the Mac sleeps, or somebody else's
//     account has the screen. Nor can it be held to talk then.
//   - Its buttons (Stop, Replay, Mute) and its menu leave the assistant a note
//     too (ask.json, which orb_controls.py reads). An icon in the menu bar has
//     the same menu, and counts jobs and unread messages (tray.js).
//   - An alert shows on a card beside the orb, in a second window that's only
//     there while there is one. The assistant leaves them in orb/alerts; the
//     orb says which are on the screen and which were closed. If it doesn't,
//     the assistant uses macOS's own notifications instead.
//   - While the assistant is being installed, the orb is getting its new name
//     or a wake name is being made, a card says how far it is, in a third
//     window of the same kind.
//   - The document that's up and the conversation each have a panel beside the
//     orb that can be typed in. The assistant leaves the document ready to draw
//     (document.json) and the orb says when it's drawn or closed. What's typed
//     is left for the assistant, and taken back if it doesn't pick it up, so
//     nothing is ever said to be sent that wasn't. Where a panel was put and
//     how big it is are kept (panels.json).
//   - Pictures the assistant found have a panel too, and so do the plan's
//     meters where the owner switched them on. The orb fetches no picture: the
//     assistant did, checked it and made it again, and a page gets only the
//     ones the assistant says are up.
//   - How the orb looks (looks.json) is changed out loud, in setup, or on a
//     panel with sliders, and shows as they move. Thinking stays amber and an
//     alert stays red and solid, whatever is picked.
//   - Setup has a window of its own, an ordinary one that's typed in. It opens
//     only when somebody clicks the button for it on that card, or its line in
//     the orb's menu. The program behind it (setup_window.py) asks the
//     questions and checks the answers; the orb only shows the one and passes
//     on the other, and keeps neither.
//   - Those two are the only programs it starts, install_steps.py with one of
//     three words and setup_window.py, and only for a click. Where they are was
//     written into the sealed archive when it was built, and nothing a page
//     says goes into which one it is.
//   - It beats every ten seconds (beat.json), so the assistant knows whether
//     it's up and could be seen, and the watch for dead lines whether it hangs.
"use strict";

const crypto = require("crypto");
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { app, BrowserWindow, Menu, clipboard, ipcMain, powerMonitor, protocol, screen, session } = require("electron");
const { look, card, json, setUp, setupLine, running, paper, conversation, pictures, plan, counts, looks, fit, LIMITS, USUAL,
  NOTHING } = require("./state.js");
const { putUp, inWords } = require("./tray.js");

const WIDTH = 300;                            // the orb and its rings are this wide and this high, at the usual size
const UNDER = 84;                             // and under it there's room for the words and three jobs (orb.css)
const HOLD = 0.29;                            // from the orb's middle to its edge, as in orb.css: this much of its width
const MARGIN = 32;
const PAGE = "orb://app/orb.html";
const CARDS_WIDTH = 300;                      // the alerts' window; as high as what's in it, up to a limit
const CARDS_HEIGHT = 420;
const CARDS_GAP = 8;
const CARDS_PAGE = "orb://app/alert.html";
const INSTALL_HEIGHT = 520;
const INSTALL_PAGE = "orb://app/installer.html";
const PANEL_PAGE = "orb://app/panel.html";
const LOOKS_PAGE = "orb://app/looks.html";
const PANELS = {
  document: { width: 440, height: 560, page: PANEL_PAGE },
  conversation: { width: 380, height: 520, page: PANEL_PAGE },
  pictures: { width: 460, height: 520, page: PANEL_PAGE },
  usage: { width: 320, height: 260, page: PANEL_PAGE },
  looks: { width: 340, height: 430, page: LOOKS_PAGE },
};
const PANEL_LEAST = { width: 300, height: 240 };
const SCALES = [0.85, 1, 1.2, 1.45, 1.75];    // how big its words are; the window goes with them
const SETUP_BUTTONS = 70;                     // how high the row of buttons at its foot is (setup.css)
const SETUP_SIZE = { width: 560, height: 640 };
const SETUP_PAGE = "orb://app/setup.html";
const PAGES = {                               // everything a page may load, and what each one is
  "orb.html": "text/html; charset=utf-8",
  "orb.css": "text/css; charset=utf-8",
  "orb.js": "text/javascript; charset=utf-8",
  "face.js": "text/javascript; charset=utf-8",
  "noise.js": "text/javascript; charset=utf-8",
  "alert.html": "text/html; charset=utf-8",
  "alert.css": "text/css; charset=utf-8",
  "alert.js": "text/javascript; charset=utf-8",
  "installer.html": "text/html; charset=utf-8",
  "installer.js": "text/javascript; charset=utf-8",
  "setup.html": "text/html; charset=utf-8",
  "setup.css": "text/css; charset=utf-8",
  "setup.js": "text/javascript; charset=utf-8",
  "panel.html": "text/html; charset=utf-8",
  "panel.css": "text/css; charset=utf-8",
  "panel.js": "text/javascript; charset=utf-8",
  "cards.js": "text/javascript; charset=utf-8",
  "looks.html": "text/html; charset=utf-8",
  "looks.js": "text/javascript; charset=utf-8",
};
const PICTURE_PAGE = /^picture\/([0-9a-f]{24})(\.small)?\.jpg$/;      // and a picture that's up
const BIGGEST_PICTURE = 20 * 1024 * 1024;     // pictures.py makes them far smaller
const POLICY = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
  + "connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
const RELOADS = 3;                            // this many close together is a real fault, so it waits longer
const RELOADS_IN_MS = 5 * 60 * 1000;
const LOOK_MS = 200;                          // how often it looks at what the assistant is doing
const LOOK_FAST_MS = 66;                      // and while there's a voice to move with, or it's held
const ALERTS_MS = 500;                        // how often it looks for alerts; the assistant waits 4 seconds
const CARDS_AGAIN_MS = 10000;                 // if their window breaks
const MOST_ALERTS = 20;
const TAKEN_MS = 3000;                        // how long what's typed waits to be picked up (orb_controls.py takes it until 5 seconds)
const TOLD_FRESH_S = 5;                       // a panel asked for out loud longer ago than this isn't done late
const MAY_START = {                           // the only programs, and the words each is given
  again: ["assistant.install_steps", "again"],
  rename: ["assistant.install_steps", "rename"],
  wake: ["assistant.install_steps", "wake"],
  setup: ["assistant.setup_window"],
};
const SETUP_SAYS = ["answer", "later", "open", "go", "list", "again", "say", "play", "stop"];      // what may be clicked there
const SETUP_PAGE_DRAWS = 3;                   // which of setup_window.py's screens this orb can draw (PAGE there)
const MOST_TYPED = 4000;                      // letters in one answer (setup_window.py, MOST) or one reply (panel.html)
const MOST_COPIED = 100000;
const MOST_ABOUT = 120;                       // which document or line a reply is about
const DRAFT_KEPT_MS = 60 * 60 * 1000;         // how long words typed in a panel that went away are kept for the next one
const MOST_SAID = 1024 * 1024;                // from setup's program at once; one screen of it is a few thousand
const UNSTUCK_MS = 250;                       // how long setup's window has to get the keyboard, and how long it's away if it didn't
const STARTING_MS = 15000;                    // how long its button rests; by then the card says how it went
const WOKE_MS = 15000;                        // after a sleep, everything the assistant left is old
const BEAT_MS = 10000;                        // orb_controls.py takes one 30 seconds old for a stopped orb

// Written by orb_build.py: {"name", "home", "folder", "second"}.
const BUILT = JSON.parse(fs.readFileSync(path.join(__dirname, "built.json"), "utf8"));
const FOLDER = path.join(BUILT.home, "orb", "window");

let win = null;
let wide = WIDTH;                             // its window, at the size it's set to
let high = WIDTH + UNDER;
let anchor = null;                            // the orb's middle while only its size changes, so it can go back exactly
let how = { ...USUAL };                       // how it looks (state.js)
let looksAt = 0;                              // when that was last read
let bar = null;                               // the icon in the menu bar
let barAt = 0;
let moving = null;                            // where the pointer took hold of the window
let goneAt = [];
let press = null;                             // one hold of the orb to talk: the name its notes go by
let since = 0;                                // when it began
let shown = "";                               // what the page was last told
let looking = null;                           // the timer for the next look
let can = NOTHING;                            // which buttons would do anything (state.js)
let alerts = [];                              // the ones to show, newest first
let alertsAt = 0;                             // when it last looked for them
const closedHere = new Map();                 // the ones closed, by id, in case that couldn't be saved
let cards = null;                             // their window, while there are any
let cardsReady = false;
let cardsShown = "";                          // what its page was last told
let cardsNotBefore = 0;
let cardsHeight = 40;
let install = null;                           // the install's window, while its card is up
let installReady = false;
let installShown = "";
let installNotBefore = 0;
let installHeight = 40;
let installCard = null;                       // what's on it, or would be if it hadn't been closed
let installClosed = [];                       // the keys of the last few that were
let started = null;                           // {at, key, failed}: the button on it was just clicked
const panels = new Map();                     // the ones that are open, by which: {win, ready, shown, held, sending}
const panelNotBefore = {};                    // if one breaks
let panelsAt = 0;                             // when it last looked at what they show
let lastPanel = "";                           // the one "that" means, when somebody says "close that"
let kept = {};                                // where each was put and how big it is, by which
const opened = new Set();                     // the ones somebody asked for, which stay until they're closed
let paperClosed = "";                         // the showing of a document that was closed
let picturesClosed = "";                      // and of pictures
let picturesDrawn = { key: "", n: 0 };        // how many of them the page had on it
const drafts = new Map();                     // what's typed and not sent, by which: {text, about, began, at, failed}
let toldId = null;                            // the last thing asked for out loud
let setup = null;                             // setup's window and the program behind it, while it's open
let quitting = false;
let wokeAt = -WOKE_MS;
const resting = new Set();                    // why nobody can see it: "locked", "asleep", "away"

// Chromium listens to switches of its own (one opens it to a debugger), and
// nothing that starts the orb has a reason to give it any.
if (process.argv.length > 1) process.exit(1);

fs.mkdirSync(FOLDER, { recursive: true, mode: 0o700 });
app.setPath("userData", FOLDER);
app.setName(BUILT.name);
app.enableSandbox();
protocol.registerSchemesAsPrivileged([{ scheme: "orb", privileges: { standard: true, secure: true } }]);
if (!app.requestSingleInstanceLock()) process.exit(0);

function note(what) {
  try {
    fs.appendFileSync(path.join(FOLDER, "orb.log"), `${new Date().toISOString()} ${what}\n`, { mode: 0o600 });
  } catch { /* the orb matters more than the note */ }
}

// ---- where it sits ----------------------------------------------------------------

const PLACE = path.join(FOLDER, "place.json");

function corner() {
  const a = screen.getPrimaryDisplay().workArea;
  return { x: a.x + a.width - wide - MARGIN, y: a.y + MARGIN };
}

// The nearest place to `at` where all of it is on a screen.
function onScreen(at) {
  const a = screen.getDisplayNearestPoint({ x: at.x + wide / 2, y: at.y + high / 2 }).workArea;
  return {
    x: Math.round(Math.min(Math.max(at.x, a.x), Math.max(a.x, a.x + a.width - wide))),
    y: Math.round(Math.min(Math.max(at.y, a.y), Math.max(a.y, a.y + a.height - high))),
  };
}

function savedPlace() {
  try {
    const p = JSON.parse(fs.readFileSync(PLACE, "utf8"));
    if (Number.isFinite(p.x) && Number.isFinite(p.y)) return { x: Math.round(p.x), y: Math.round(p.y) };
  } catch { /* never moved, or no use */ }
  return corner();
}

function savePlace(at) {
  try {
    fs.writeFileSync(PLACE, JSON.stringify(at), { mode: 0o600 });
  } catch { note("where the orb was left couldn't be saved"); }
}

function put(at) {
  anchor = null;
  if (win) win.setBounds({ ...onScreen(at), width: wide, height: high });
  placeCards();
  placePanels(true);
}

// ---- how it looks -----------------------------------------------------------------

const LOOKS = path.join(BUILT.home, "orb");

// Its middle stays where it is, as far as the screen allows. The words under
// it keep their size.
function resize() {
  const to = 2 * Math.round((WIDTH * how.size) / 200);
  if (to === wide) return;
  if (win && !anchor) {
    const b = win.getBounds();
    anchor = { x: b.x + wide / 2, y: b.y + wide / 2 };
  }
  wide = to;
  high = to + UNDER;
  if (!win) return;
  moving = null;                              // where it was taken hold of isn't there any more
  const at = onScreen({ x: anchor.x - wide / 2, y: anchor.y - wide / 2 });
  win.setBounds({ ...at, width: wide, height: high });
  savePlace(at);
  placeCards();
  placePanels(true);                          // but for one with a slider being moved
}

function lookLike(now) {
  how = now;
  resize();
}

// What was said out loud or picked in setup is in the file. While a slider is
// being moved, the slider says.
function lookAtLooks() {
  const now = Date.now();
  if ((now - looksAt < ALERTS_MS && now >= looksAt) || panels.get("looks")?.sliding) return;
  looksAt = now;
  lookLike(looks(BUILT.home));
}

function saveLooks(p, now) {
  p.trouble = "";
  try {
    leaveFile(LOOKS, "looks.json", JSON.stringify(now));
  } catch (e) {
    note(`how the orb looks couldn't be saved (${e.code || e.name})`);
    p.trouble = "That couldn't be saved, so it's as it was.";
  }
  looksAt = 0;
  lookAtLooks();                              // what the file says now, whether that worked or not
  placePanels();
  lookNow();
}

// ---- what it leaves for the assistant ----------------------------------------------------

const STATE = path.join(BUILT.home, "state");

function leaveFile(folder, name, what) {
  const part = path.join(folder, `.${name}.${process.pid}`);
  fs.mkdirSync(folder, { recursive: true, mode: 0o700 });
  fs.writeFileSync(part, what, { mode: 0o600 });
  fs.renameSync(part, path.join(folder, name));      // whole or not at all
}

let beatFailed = false;
function beat() {
  const now = { at: Date.now() / 1000, pid: process.pid, seen: Boolean(win) && !resting.size,
    panels: [...panels].filter(([, p]) => p.ready).map(([which]) => which) };
  try {
    leaveFile(FOLDER, "beat.json", JSON.stringify(now));
    beatFailed = false;
  } catch (e) {
    if (!beatFailed) note(`the orb's beat couldn't be saved (${e.code || e.name})`);
    beatFailed = true;
  }
}

// One of the buttons, or the same thing from the menu.
function ask(what) {
  const may = { stop: can.stop, replay: can.replay, mute: can.mute && !can.muted, unmute: can.mute && can.muted };
  if (!Object.hasOwn(may, what) || !may[what] || resting.size) return;
  try {
    const id = crypto.randomBytes(8).toString("hex");
    leaveFile(STATE, "ask.json", JSON.stringify({ id, what, ts: Date.now() / 1000 }));
  } catch (e) { note(`the assistant couldn't be told a button was pressed (${e.code || e.name})`); }
}

// ---- holding it to talk --------------------------------------------------------------

function leave(down) {
  try {
    leaveFile(STATE, "talk.json", JSON.stringify({ id: press, down, ts: Date.now() / 1000 }));
  } catch (e) { note(`the assistant couldn't be told the orb is held (${e.code || e.name})`); }
}

function letGo() {
  if (!press) return;
  leave(false);
  press = null;
}

// The pointer itself has to be on the orb, whatever the page says. A hand may
// drift a little before it counts as a hold (preload.js, MOVE_PX), so there's
// room for that.
function pointed() {
  const at = screen.getCursorScreenPoint();
  const b = win.getBounds();
  return Math.hypot(at.x - (b.x + wide / 2), at.y - (b.y + wide / 2)) <= HOLD * wide + 8;
}

// ---- showing what the assistant is doing ------------------------------------------------

function tell() {
  clearTimeout(looking);
  if (!win) return;
  if (!resting.size) {
    lookAtLooks();
    lookForAlerts();
    lookAtTheInstall();
    lookAtPanels();
    lookAtTheBar();
  }
  const held = press ? (Date.now() - since) / 1000 : null;
  const seen = resting.size ? { mood: "rest", words: "", wave: null, jobs: [], can: NOTHING }
    : look(BUILT.home, BUILT.name, held, Date.now() / 1000, alerts.some((a) => !a.gentle), justWoke());
  can = seen.can;
  seen.looks = { color: how.color, clear: how.clear, speed: how.speed };
  const now = JSON.stringify(seen);
  if (now !== shown) {
    shown = now;
    win.webContents.send("orb-state", seen);
  }
  if (!resting.size) looking = setTimeout(tell, seen.mood === "speaking" || press ? LOOK_FAST_MS : LOOK_MS);
}

function rest(why, on) {
  if (on) {
    resting.add(why);
    letGo();
  } else {
    resting.delete(why);
  }
  beat();
  alertsAt = panelsAt = barAt = 0;
  for (const p of panels.values()) {
    p.shown = "";                             // drawn again, so it's said again that it's drawn
    p.sliding = false;
  }
  tell();
}

// ---- alerts ------------------------------------------------------------------------------

const ALERTS = path.join(BUILT.home, "orb", "alerts");
const ALERT = /^([0-9a-f]{12})\.json$/;

function openAlerts() {
  let names;
  try {
    names = fs.readdirSync(ALERTS);
  } catch {
    return [];
  }
  const there = new Set(names);
  const open = [];
  for (const name of names) {
    const id = (ALERT.exec(name) || [])[1];
    if (!id || there.has(`${id}.closed`)) continue;
    const { go, at, title, text, security, gentle } = json(path.join(ALERTS, name));
    if (![go, title, text].every((s) => typeof s === "string") || !Number.isFinite(at)) continue;
    if (closedHere.get(id) === go) continue;
    open.push({ id, go, at, title: title.slice(0, 200), text: text.slice(0, 1000), security: security === true,
      gentle: gentle === true });
  }
  return open.sort((a, b) => b.at - a.at || (a.id < b.id ? -1 : 1)).slice(0, MOST_ALERTS);
}

function lookForAlerts() {
  const now = Date.now();
  if (now - alertsAt < ALERTS_MS && now >= alertsAt) return;
  alertsAt = now;
  alerts = openAlerts();
  if (!alerts.length) {
    if (cards) cards.destroy();
    return;
  }
  if (!cards) {
    if (now >= cardsNotBefore) openCards();
    return;
  }
  const show = JSON.stringify(alerts);
  if (cardsReady && show !== cardsShown) {
    cardsShown = show;
    cards.webContents.send("alerts", alerts);
  }
}

// Where the alerts go while setup is open, and the install's card: where they
// cover the least of it and of the others there, and its row of buttons last of
// all, or nothing more could be answered.
function clearOfSetup(x, y, height, others, a) {
  const s = setup.win.getBounds();
  const h = Math.min(height, a.height);
  const shared = (X, Y, o) => Math.max(0, Math.min(X + CARDS_WIDTH, o.x + o.width) - Math.max(X, o.x))
    * Math.max(0, Math.min(Y + h, o.y + o.height) - Math.max(Y, o.y));
  const covers = ([X, Y]) => [s, ...others].reduce((sum, o) => sum + shared(X, Y, o), 0)
    + 100 * shared(X, Y, { ...s, y: s.y + s.height - SETUP_BUTTONS, height: SETUP_BUTTONS });
  const on = (Y) => Math.round(Math.max(a.y, Math.min(Y, a.y + a.height - h)));
  const places = [y, a.y, a.y + a.height - h].flatMap((Y) => [x, a.x + a.width - CARDS_WIDTH, a.x].map((X) => [Math.round(X), on(Y)]));
  return places.reduce((best, one) => (covers(one) < covers(best) ? one : best));
}

// Beside the orb, on the side with room for it. The install's goes under the
// alerts, or past them if it wouldn't fit there and there's room.
function placeCards() {
  if (!win || !(cards || install)) return;
  const b = win.getBounds();
  const a = screen.getDisplayNearestPoint({ x: b.x + wide / 2, y: b.y + high / 2 }).workArea;
  const left = b.x - CARDS_WIDTH - CARDS_GAP;
  let x = left >= a.x ? left : Math.min(b.x + wide + CARDS_GAP, a.x + a.width - CARDS_WIDTH);
  let top = b.y;
  const set = (which, height) => {
    const y = Math.max(a.y, Math.min(top, a.y + a.height - height));
    which.setBounds({ x: Math.round(x), y: Math.round(y), width: CARDS_WIDTH, height });
    return y + height + CARDS_GAP;
  };
  if (cards && setup) [x, top] = clearOfSetup(x, top, cardsHeight, [b], a);
  if (cards) top = set(cards, cardsHeight);
  if (!install) return placePanels();
  if (cards && top + installHeight > a.y + a.height) {
    const past = x < b.x ? [x - CARDS_WIDTH - CARDS_GAP, b.x + wide + CARDS_GAP] : [x + CARDS_WIDTH + CARDS_GAP];
    const room = past.find((at) => at >= a.x && at + CARDS_WIDTH <= a.x + a.width);
    if (room !== undefined) [x, top] = [room, b.y];
  }
  if (setup) [x, top] = clearOfSetup(x, top, installHeight, cards ? [b, cards.getBounds()] : [b], a);
  set(install, installHeight);
  placePanels();
}

// A window for cards beside the orb. `on` is told when it's made, when its
// page is ready, when it broke, and when it's gone.
function openBeside(page, height, whose, on) {
  const mine = makeWindow({ x: 0, y: 0, width: CARDS_WIDTH, height });
  let gone = false;
  const broke = (why) => {
    if (gone) return;
    note(`the ${whose} window is gone (${why})`);
    on.broke();
    mine.destroy();
  };
  mine.webContents.on("render-process-gone", (_e, d) => broke(d.reason));
  mine.on("closed", () => { gone = true; on.closed(mine); });
  mine.webContents.on("did-finish-load", () => { if (!gone) on.ready(mine); });
  on.made(mine);
  placeCards();
  mine.loadURL(page).catch((e) => broke(e.code || e.name));
}

function openCards() {
  cardsReady = false;
  cardsShown = "";
  openBeside(CARDS_PAGE, cardsHeight, "alerts'", {
    made: (mine) => { cards = mine; },
    broke: () => { cardsNotBefore = Date.now() + CARDS_AGAIN_MS; },
    closed: (mine) => { if (cards === mine) cards = null; placeCards(); },
    ready: (mine) => {
      mine.showInactive();                    // empty and see-through until it's told what to show
      cardsReady = true;
      alertsAt = 0;
      lookForAlerts();
    },
  });
}

function closeAlert(id) {
  const it = alerts.find((a) => a.id === id);
  if (!it) return;
  closedHere.set(id, it.go);
  try {
    leaveFile(ALERTS, `${id}.closed`, it.go);
  } catch (e) { note(`the assistant couldn't be told an alert was closed (${e.code || e.name})`); }
  alertsAt = 0;
  tell();
}

// ---- the install, and a new name ---------------------------------------------------------------

const CLOSED = path.join(FOLDER, "installer.json");
const justWoke = () => Date.now() - wokeAt < WOKE_MS;

function lookAtTheInstall() {
  if (!win || quitting) return;               // a card opened now would be left by itself
  const now = Date.now();
  installCard = card(BUILT, now / 1000, justWoke(), installClosed);
  if (started && (!installCard || installCard.key !== started.key || now - started.at > STARTING_MS) && !started.failed) started = null;
  // While setup is open, only an install that's at work has anything to add.
  if (!installCard || installClosed.includes(installCard.key) || (setup && installCard.state !== "working")) {
    if (install) install.destroy();
    return;
  }
  if (!install) {
    if (now >= installNotBefore) openInstall();
    return;
  }
  const { title, steps, words, ask: password, trouble, amount, close, button } = installCard;
  const failed = started && started.failed && started.key === installCard.key;
  const show = { title, steps, words, ask: password, amount, close, button, busy: Boolean(started) && !failed,
    trouble: failed ? "It couldn't be started. In Terminal, ./start.sh in the assistant's folder does the same." : trouble };
  const text = JSON.stringify(show);
  if (installReady && text !== installShown) {
    installShown = text;
    install.webContents.send("installer", show);
  }
}

function openInstall() {
  installReady = false;
  installShown = "";
  openBeside(INSTALL_PAGE, installHeight, "install's", {
    made: (mine) => { install = mine; },
    broke: () => { installNotBefore = Date.now() + CARDS_AGAIN_MS; },
    closed: (mine) => { if (install === mine) install = null; },
    ready: (mine) => {
      mine.showInactive();
      installReady = true;
      lookAtTheInstall();
    },
  });
}

// The one place the orb starts anything. In a group of its own: it outlives
// the orb, which it may be about to replace.
function run(what, stdio) {
  const me = os.userInfo();
  const env = { HOME: me.homedir, USER: me.username, LOGNAME: me.username, TMPDIR: os.tmpdir(), LANG: "en_US.UTF-8",
    PATH: `${me.homedir}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`,
    ...(BUILT.second ? { ASSISTANT_HOME: BUILT.home } : {}) };
  const child = spawn(path.join(BUILT.folder, ".venv", "bin", "python"), ["-m", ...MAY_START[what]],
    { cwd: BUILT.folder, env, detached: true, stdio });
  child.unref();
  return child;
}

// The card's button. Only what it offers just now, and once until it says how
// that went.
function start(what) {
  if (!Object.hasOwn(MAY_START, what) || !installCard || !installCard.button || installCard.button.do !== what) return;
  if (what === "setup") {
    openSetup("go");
    return;
  }
  if (started && !started.failed) return;
  const mine = started = { at: Date.now(), key: installCard.key, failed: false };
  const failed = (why) => {
    note(`the install couldn't be started (${why})`);
    mine.failed = true;
  };
  try {
    run(what, "ignore").on("error", (e) => failed(e.code || e.name));
  } catch (e) { failed(e.code || e.name); }
}

function setClosed(key) {
  installClosed = key ? [key, ...installClosed.filter((k) => k !== key)].slice(0, 4) : [];
  try {
    leaveFile(FOLDER, "installer.json", JSON.stringify({ closed: installClosed }));
  } catch (e) { note(`which card was closed couldn't be saved (${e.code || e.name})`); }
  lookAtTheInstall();
}

// ---- the panels ----------------------------------------------------------------------------

const KEPT = path.join(FOLDER, "panels.json");
const TYPED = path.join(STATE, "typed");

// What was kept of one, whatever the file says: {width, height, scale, at}.
function howIsIt(which) {
  const k = kept[which] && typeof kept[which] === "object" ? kept[which] : {};
  const size = (v, least, usual) => (Number.isFinite(v) ? Math.max(least, Math.round(v)) : usual);
  const at = k.at && Number.isFinite(k.at.x) && Number.isFinite(k.at.y) ? { x: Math.round(k.at.x), y: Math.round(k.at.y) } : null;
  return { width: size(k.width, PANEL_LEAST.width, PANELS[which].width),
    height: size(k.height, PANEL_LEAST.height, PANELS[which].height), scale: SCALES.includes(k.scale) ? k.scale : 1, at };
}

function keep(which, more) {
  kept[which] = { ...howIsIt(which), ...more };
}

function saveKept() {
  try {
    leaveFile(FOLDER, "panels.json", JSON.stringify(kept));
  } catch (e) { note(`where the panels are couldn't be saved (${e.code || e.name})`); }
}

const overlap = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;

// All of it on the screen it's nearest, and no bigger than that screen.
function fitted(b) {
  const a = screen.getDisplayNearestPoint({ x: Math.round(b.x + b.width / 2), y: Math.round(b.y + b.height / 2) }).workArea;
  const width = Math.min(b.width, a.width);
  const height = Math.min(b.height, a.height);
  return { x: Math.round(Math.min(Math.max(b.x, a.x), a.x + a.width - width)),
    y: Math.round(Math.min(Math.max(b.y, a.y), a.y + a.height - height)), width, height };
}

// Beside the orb, as near as there's room clear of it, the cards and the other
// panels. `moved`: the orb did, so they go with it; otherwise one that's in
// nobody's way stays put. One that was put somewhere by hand stays there.
function placePanels(moved = false) {
  if (!win || !panels.size) return;
  const orb = win.getBounds();
  const a = screen.getDisplayNearestPoint({ x: orb.x + wide / 2, y: orb.y + high / 2 }).workArea;
  const inTheWay = [orb, ...[cards, install, setup && setup.win].filter(Boolean).map((w) => w.getBounds())];
  let covered = 0;
  const mine = [...panels].filter(([, p]) => !p.held && !p.sliding);
  for (const [which, p] of mine) {
    const { at, width, height } = howIsIt(which);
    if (!at) continue;
    p.win.setBounds(fitted({ ...at, width, height }));
    inTheWay.push(p.win.getBounds());
  }
  for (const [which, p] of mine) {
    const { at, width: across, height: down } = howIsIt(which);
    if (at) continue;
    const size = { width: Math.min(across, a.width), height: Math.min(down, a.height) };
    const was = p.win.getBounds();
    const clear = (b) => b.x >= a.x && b.x + b.width <= a.x + a.width && !inTheWay.some((o) => overlap(o, b));
    const y = Math.round(Math.min(Math.max(orb.y, a.y), a.y + a.height - size.height));
    const beside = (b) => Math.abs(b.x + b.width / 2 - (orb.x + orb.width / 2));
    const spots = inTheWay.flatMap((o) => [o.x - CARDS_GAP - size.width, o.x + o.width + CARDS_GAP])
      .map((x) => ({ x: Math.round(x), y, ...size })).filter(clear).sort((m, n) => beside(m) - beside(n));
    const stays = p.placed && !moved && was.width === size.width && was.height === size.height && clear(was);
    // With no room clear of everything it's still on the screen, each a little
    // off the last, and the orb and the cards are over it.
    if (!stays && spots[0]) p.win.setBounds(spots[0]);
    else if (!stays) {
      const off = 32 * covered++;
      p.win.setBounds(fitted({ x: orb.x - CARDS_GAP - size.width - off, y: y + off, ...size }));
    }
    p.placed = true;
    inTheWay.push(p.win.getBounds());
  }
  for (const w of [covered && win, cards, install]) if (w && w.isVisible()) w.moveTop();
}

// `byHand`: somebody clicked for it, so it's the one they'd type in.
function openPanel(which, byHand = false) {
  const { width, height } = howIsIt(which);
  const p = { win: null, ready: false, shown: "", held: null, keyAt: 0, sending: false, placed: false,
    sliding: false, was: how, trouble: "" };  // for the orb's looks: a slider is held, how they were, what went wrong
  p.win = makeWindow({ ...fitted({ ...win.getBounds(), width, height }) });
  if (setup) p.win.setAlwaysOnTop(false);     // never over what setup is asking
  panels.set(which, p);
  lastPanel = which;
  const broke = (why) => {
    if (panels.get(which) !== p) return;
    note(`the ${which} panel is gone (${why})`);
    panelNotBefore[which] = Date.now() + CARDS_AGAIN_MS;
    p.win.destroy();
  };
  p.win.webContents.on("render-process-gone", (_e, d) => broke(d.reason));
  p.win.webContents.on("before-input-event", (e, key) => {
    p.keyAt = Date.now();
    lastPanel = which;
    shortcut(p, which, e, key);
  });
  p.win.webContents.on("before-mouse-event", (_e, mouse) => { if (mouse.type === "mouseDown") lastPanel = which; });
  p.win.on("closed", () => {
    if (panels.get(which) === p) panels.delete(which);
    if (lastPanel === which) lastPanel = [...panels.keys()].at(-1) || "";
    beat();
  });
  p.win.webContents.on("did-finish-load", () => {
    if (panels.get(which) !== p) return;
    p.ready = true;
    p.shown = "";
    tellPanel(which, p);                      // so it isn't empty when it's first seen
    giveBack(which, p);
    if (byHand) {
      p.win.show();
      p.win.webContents.send("panel-type");
    } else {
      p.win.showInactive();
    }
    beat();
  });
  placePanels();
  p.win.loadURL(PANELS[which].page).catch((e) => broke(e.code || e.name));
}

// The usual keys. There's no menu on the menu bar to do them.
function shortcut(p, which, e, key) {
  if (key.type !== "keyDown" || !key.meta || key.control || key.alt) return;
  const wc = p.win.webContents;
  const does = { c: () => wc.copy(), v: () => wc.paste(), x: () => wc.cut(), a: () => wc.selectAll(),
    z: () => (key.shift ? wc.redo() : wc.undo()), w: () => closePanel(which) };
  const letter = String(key.key).toLowerCase();
  if (!Object.hasOwn(does, letter)) return;
  e.preventDefault();
  does[letter]();
}

function lookAtPanels() {
  const now = Date.now();
  heedWhatWasSaid();
  if (!win || quitting || (now - panelsAt < ALERTS_MS && now >= panelsAt)) return;
  panelsAt = now;
  for (const which of Object.keys(PANELS)) {
    const p = panels.get(which);
    const its = whatIn(which, p);
    if (p && !its) p.win.destroy();
    else if (p) tellPanel(which, p, its);
    else if (its && now >= (panelNotBefore[which] || 0)) openPanel(which);
  }
}

// What's in one, or null if it isn't to be up. The document and the pictures
// come by themselves and stay until they're closed or taken down; the rest are
// there when somebody asked for them.
function whatIn(which, p) {
  if (which === "document") {
    const up = paper(BUILT.home);
    return up && up.key !== paperClosed ? up : null;
  }
  if (which === "pictures") {
    const up = pictures(BUILT.home);
    return up && !up.closed && up.key !== picturesClosed ? { key: up.key, words: up.words, shown: up.shown } : null;
  }
  if (!opened.has(which)) return null;
  if (which === "conversation") return conversation(BUILT.home);
  if (which === "usage") return plan(BUILT.home);
  const same = (one) => Object.keys(LIMITS).every((part) => how[part] === one[part]);
  return { looks: how, changed: Boolean(p) && !same(p.was), usual: same(USUAL), trouble: p ? p.trouble : "" };
}

function tellPanel(which, p, its = whatIn(which, p)) {
  if (!p.ready || !its || p.sliding) return;
  const show = { which, name: BUILT.name, scale: howIsIt(which).scale, running: running(BUILT.home, Date.now() / 1000),
    doing: "", ...its };
  const text = JSON.stringify(show);
  if (text === p.shown) return;
  if (its.key && p.key !== its.key) lastPanel = which;       // another went up
  p.key = its.key;
  p.shown = text;
  p.win.webContents.send("panel", show);
}

function lookNow() {
  panelsAt = 0;
  lookAtPanels();
}

function closePanel(which) {
  const p = panels.get(which);
  if (!p) return;
  opened.delete(which);
  if (p.key) {                                // the one that's on it: another may have gone up just now
    if (which === "pictures") picturesClosed = p.key;      // in case that can't be saved
    else paperClosed = p.key;
    try {
      leaveFile(STATE, `${which}_closed.json`, JSON.stringify({ key: p.key }));
    } catch (e) { note(`the assistant couldn't be told the ${which} panel was closed (${e.code || e.name})`); }
  }
  p.win.destroy();
}

// Somebody asked for one. Pictures that were closed come back.
function bring(which, byHand = false) {
  if (resting.size || !win) return;
  if (which === "pictures") {
    picturesClosed = "";
    try {
      fs.unlinkSync(path.join(STATE, "pictures_closed.json"));
    } catch { /* they weren't */ }
  } else if (which !== "document") {
    opened.add(which);
  }
  const p = panels.get(which);
  if (!whatIn(which, p)) {
    opened.delete(which);                     // there's nothing to show in it
  } else if (!p) {
    openPanel(which, byHand);
  } else if (byHand) {
    p.win.show();
    p.win.webContents.send("panel-type");
  }
}

// Bigger or smaller by one step: the words, and the window with them.
function scalePanel(which, by) {
  const { width, height, scale } = howIsIt(which);
  const to = SCALES[SCALES.indexOf(scale) + by];
  if (!to) return;
  const b = panels.get(which).win.getBounds();
  const a = screen.getDisplayNearestPoint({ x: b.x, y: b.y }).workArea;
  keep(which, { scale: to, width: Math.min(a.width, Math.round((width * to) / scale)),
    height: Math.min(a.height, Math.round((height * to) / scale)) });
}

// To the next screen, as far across and down as it was on this one.
function nextScreen(which) {
  const all = screen.getAllDisplays();
  const b = panels.get(which).win.getBounds();
  const on = screen.getDisplayNearestPoint({ x: Math.round(b.x + b.width / 2), y: Math.round(b.y + b.height / 2) });
  const to = all[(all.findIndex((d) => d.id === on.id) + 1) % all.length];
  if (!to || to.id === on.id) return;
  const across = (from, size, start, room, into, space) =>
    into + (room > size ? (from - start) / (room - size) : 0) * Math.max(0, space - size);
  keep(which, { at: { x: Math.round(across(b.x, b.width, on.workArea.x, on.workArea.width, to.workArea.x, to.workArea.width)),
    y: Math.round(across(b.y, b.height, on.workArea.y, on.workArea.height, to.workArea.y, to.workArea.height)) } });
}

// Something about a panel, said out loud (console.py) and passed on by
// orb_controls.py. `which` is "" for the last one that was used.
function heedWhatWasSaid() {
  const { id, do: what, which, ts } = json(path.join(STATE, "panel.json"));
  if (typeof id !== "string" || id === toldId) return;
  toldId = id;
  if (!(Math.abs(Date.now() / 1000 - ts) < TOLD_FRESH_S)) return;
  if (what === "show") return Object.hasOwn(PANELS, which || "conversation") && bring(which || "conversation");
  const it = which || lastPanel;
  if (!panels.has(it)) return;
  if (what === "close") return closePanel(it);
  if (what === "bigger") scalePanel(it, 1);
  else if (what === "smaller") scalePanel(it, -1);
  else if (what === "move") nextScreen(it);
  else if (what === "back") keep(it, { at: null });
  else return;
  lastPanel = it;
  saveKept();
  placePanels(what === "back");
  lookNow();
}

// Words nobody has yet are never lost with their panel: closed, taken down or
// broken, the next one of its kind has them in its box again.
function keepDraft(which, text, about, began, failed) {
  if (text.trim()) drafts.set(which, { text, about, began, at: Date.now(), failed });
  else drafts.delete(which);
}

function giveBack(which, p) {
  const d = drafts.get(which);
  if (d && Date.now() - d.at < DRAFT_KEPT_MS) p.win.webContents.send("panel-back", d);
  else drafts.delete(which);
}

function forgetTyped() {                       // left by an orb that ended with one on its way
  try {
    for (const f of fs.readdirSync(TYPED)) fs.unlinkSync(path.join(TYPED, f));
  } catch { /* there are none, or the assistant has it */ }
}

// What was typed is a file the assistant takes by removing it. If it's still
// there after a while, nobody is taking them, and it's taken back: whichever of
// the two removes it has it, so it's never both sent and kept.
function sendTyped(which, p, text, about, began) {
  const now = Date.now();
  const name = `${crypto.randomBytes(8).toString("hex")}.json`;
  const file = path.join(TYPED, name);
  const went = (how) => {
    p.sending = how === "sending";
    if (how === "failed") keepDraft(which, text, about, began, true);
    const there = panels.get(which);
    if (there === p) p.win.webContents.send("panel-went", how);
    else if (there && there.ready && how === "failed") giveBack(which, there);      // it was closed, and opened again
  };
  drafts.delete(which);
  went("sending");
  try {
    leaveFile(TYPED, name, JSON.stringify({ text, about, began, ts: now / 1000 }));
  } catch (e) {
    note(`the assistant couldn't be given what was typed (${e.code || e.name})`);
    return went("failed");
  }
  const look = () => {
    if (!fs.existsSync(file)) return went("sent");
    if (Date.now() - now < TAKEN_MS) return setTimeout(look, 100);
    try {
      fs.unlinkSync(file);
      went("failed");
    } catch (e) { went(e.code === "ENOENT" ? "sent" : "failed"); }
  };
  setTimeout(look, 100);
}

// ---- setup's window ------------------------------------------------------------------------

// In the middle, or as far to one side as it takes: the orb floats over
// everything, so it would cover what there is to read.
function besideTheOrb(b, a, width) {
  const middle = a.x + (a.width - width) / 2;
  if (middle + width + CARDS_GAP <= b.x || middle >= b.x + b.width + CARDS_GAP) return Math.round(middle);
  const onTheLeft = b.x - a.x >= a.x + a.width - (b.x + b.width);
  return Math.round(onTheLeft ? Math.max(a.x, b.x - CARDS_GAP - width)
    : Math.min(a.x + a.width - width, b.x + b.width + CARDS_GAP));
}

// Setup's window in front, and typed in. The click that opened it was on the
// orb, its menu or a card, none of which take the keyboard: macOS (26.6, seen
// on a new Mac) then has this app down as the one in front while the app isn't,
// so asking for that changes nothing, and no click in the window counts. Out of
// sight for a moment, orb and all, and back again is what puts it right.
function bringUp() {
  const mine = setup;
  const up = () => { mine.win.show(); app.focus({ steal: true }); };
  up();
  if (mine.raising) return;
  mine.raising = true;
  setTimeout(() => {
    if (setup !== mine || mine.win.isFocused() || resting.size) { mine.raising = false; return; }
    app.hide();
    setTimeout(() => {
      app.show();
      mine.raising = false;
      if (setup === mine) up();
    }, UNSTUCK_MS);
  }, UNSTUCK_MS);
}

// `want`: "go" for setup itself, "list" for what can be changed. Only ever
// from a click: on the card, on the menu, or on this window's own Try again.
function openSetup(want) {
  if (resting.size || !win) return;
  if (setup) {
    bringUp();
    return;
  }
  const b = win.getBounds();
  const a = screen.getDisplayNearestPoint({ x: b.x + wide / 2, y: b.y + high / 2 }).workArea;
  const height = Math.min(SETUP_SIZE.height, a.height);
  const mine = setup = { win: null, child: null, want, now: null, stopped: false, goneAt: [] };
  mine.win = makeWindow({ x: besideTheOrb(b, a, SETUP_SIZE.width), y: Math.round(a.y + (a.height - height) / 2),
    width: SETUP_SIZE.width, height }, true);
  const again = (why) => {                    // the program goes on; only the drawing of it is gone
    if (setup !== mine) return;
    const now = Date.now();
    mine.goneAt = mine.goneAt.filter((t) => now - t < RELOADS_IN_MS).concat(now);
    note(`setup's page is gone (${why})`);
    if (mine.goneAt.length > RELOADS) mine.win.destroy();
    else setTimeout(() => { if (setup === mine) loadIt(); }, 500);
  };
  const loadIt = () => mine.win.loadURL(SETUP_PAGE).catch((e) => again(e.code || e.name));
  mine.win.webContents.on("render-process-gone", (_e, d) => again(d.reason));
  mine.win.webContents.on("did-finish-load", () => { if (setup === mine) showSetup(); });
  float();
  placePanels();
  mine.win.on("closed", () => {
    hangUp(mine);
    if (setup === mine) setup = null;
    float();
    placeCards();
    Menu.setApplicationMenu(null);
    lookAtTheInstall();
  });
  mine.win.once("ready-to-show", () => { if (setup === mine) bringUp(); });
  // Pasting takes a menu that has it, even where no menu shows.
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: BUILT.name, submenu: [{ label: "Close setup", accelerator: "Command+W", click: () => mine.win.close() }] },
    { label: "Edit", submenu: [{ role: "undo" }, { role: "redo" }, { type: "separator" }, { role: "cut" }, { role: "copy" },
      { role: "paste" }, { role: "selectAll" }] },
  ]));
  mine.win.on("moved", placeCards);
  mine.win.on("resized", placeCards);
  placeCards();                               // an alert that's up makes room
  loadIt();
  askSetup(mine);
  lookAtTheInstall();
}

// Starts the program that asks. It goes on only for the key left here, which
// works once and for half a minute, so nothing else can start it as the orb.
function askSetup(mine) {
  hangUp(mine);
  mine.stopped = false;
  mine.now = null;
  let child;
  const over = (why) => {
    if (setup !== mine || mine.child !== child || mine.stopped) return;
    note(`setup's program stopped (${why})`);
    mine.stopped = true;
    hangUp(mine);
    showSetup();
  };
  try {
    const key = crypto.randomBytes(32).toString("hex");
    leaveFile(FOLDER, "setup.key", JSON.stringify({
      sha256: crypto.createHash("sha256").update(key).digest("hex"), at: Date.now() / 1000 }));
    child = mine.child = run("setup", ["pipe", "pipe", "ignore"]);
    child.on("error", (e) => over(e.code || e.name));
    child.on("exit", (code) => over(`it ended with ${code}`));
    child.stdin.on("error", () => { /* it ended, and "exit" says so */ });
    child.stdout.on("error", () => { /* the same */ });
    child.stdout.setEncoding("utf8");
    let said = "";
    child.stdout.on("data", (text) => {
      if (setup !== mine || mine.child !== child) return;
      said += text;
      const lines = said.split("\n");
      said = lines.pop();
      if (said.length > MOST_SAID) return over("it said too much at once");
      for (const line of lines) {
        try {
          const now = JSON.parse(line);
          if (now && Number.isInteger(now.n)) mine.now = now;
        } catch { /* not something to show */ }
      }
      if (lines.length) showSetup();
    });
    child.stdin.write(`${JSON.stringify({ key, want: mine.want, page: SETUP_PAGE_DRAWS })}\n`);
  } catch (e) {
    if (!child) child = mine.child = null;
    over(e.code || e.name);
  }
}

// Closing the window ends what's asked, not what's being done: the program
// finishes the step it's in.
function hangUp(mine) {
  const { child } = mine;
  mine.child = null;
  if (!child) return;
  child.stdin?.end();                         // one that couldn't be started has neither
  child.stdout?.destroy();
}

function showSetup() {
  const { win: its, now, stopped } = setup;
  if (stopped) {
    its.webContents.send("setup", { n: -1, view: "stopped", said: [], typed: setupLine(BUILT.folder) });
  } else {
    its.webContents.send("setup", now || { n: 0, view: "working", said: [] });
  }
}

function tellSetup(what) {
  if (setup.child && !setup.stopped) setup.child.stdin.write(`${JSON.stringify(what)}\n`);
}

// ---- the window --------------------------------------------------------------------

function clicksThrough(through) {
  if (win) win.setIgnoreMouseEvents(through, { forward: true });   // forward: it still hears the pointer come back
}

const isPanel = (w) => [...panels.values()].some((p) => p.win === w);

function float() {
  for (const w of [win, ...[...panels.values()].map((p) => p.win), cards, install]) {
    if (!w) continue;
    if (setup && isPanel(w)) w.setAlwaysOnTop(false);     // under setup's window, if that's what's clicked
    else w.setAlwaysOnTop(true, "floating");
    w.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
  }
}

function load() {
  clicksThrough(true);
  win.loadURL(PAGE).catch((e) => note(`the orb's page didn't load (${e.code || e.name})`));
}

function pageGone(why) {
  if (!win) return;
  moving = null;
  letGo();
  clicksThrough(true);                        // no page to say where the orb is, so nothing is clicked by mistake
  const now = Date.now();
  goneAt = goneAt.filter((t) => now - t < RELOADS_IN_MS).concat(now);
  const wait = goneAt.length > RELOADS ? 60000 : 1000;
  note(`the orb's page is gone (${why}); loading it again in ${wait / 1000} s`);
  setTimeout(() => { if (win) load(); }, wait);
}

const SEE_THROUGH = {
  type: "panel",                              // a click on it doesn't take you out of what you're typing in
  transparent: true,
  frame: false,
  hasShadow: false,
  resizable: false,
  acceptFirstMouse: true,
};
const PLAIN = { backgroundColor: "#081020", minWidth: 420, minHeight: 360 };

// `plain`: an ordinary window, to type in, that stays where it's put.
function makeWindow(where, plain = false) {
  const made = new BrowserWindow({
    ...where,
    ...(plain ? PLAIN : SEE_THROUGH),
    title: BUILT.name,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      devTools: false,
      spellcheck: false,
    },
  });
  // Asks macOS to leave it out of screen shares and recordings. Newer ones
  // may not listen, so this is never promised as privacy.
  made.setContentProtection(true);
  if (!plain) {
    made.setAlwaysOnTop(true, "floating");
    made.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
  }
  made.on("unresponsive", () => made.webContents.forcefullyCrashRenderer());   // then it's gone, and opened again
  made.on("page-title-updated", (e) => e.preventDefault());
  return made;
}

function open() {
  lookLike(looks(BUILT.home));                // first, so it's the right size from the start
  win = makeWindow({ ...onScreen(savedPlace()), width: wide, height: high });
  win.webContents.on("render-process-gone", (_e, d) => pageGone(d.reason));
  win.on("closed", () => { letGo(); win = null; for (const w of [cards, install, setup && setup.win, ...[...panels.values()].map((p) => p.win)]) if (w) w.destroy(); });
  win.webContents.on("did-finish-load", () => { shown = ""; tell(); });      // a new page knows nothing yet
  win.once("ready-to-show", () => win.showInactive());
  load();
}

// ---- keeping it closed in --------------------------------------------------------------

async function page(request) {
  const url = new URL(request.url);
  const name = url.pathname.slice(1);
  const as = (what, type) => new Response(what, {
    headers: { "content-type": type, "content-security-policy": POLICY, "x-content-type-options": "nosniff" } });
  if (request.method === "GET" && url.host === "app") {
    if (Object.hasOwn(PAGES, name)) return as(await fs.promises.readFile(path.join(__dirname, name)), PAGES[name]);
    const [, id, small] = PICTURE_PAGE.exec(name) || [];
    const jpeg = id && await picture(id, Boolean(small));
    if (jpeg) return as(jpeg, "image/jpeg");
  }
  return new Response("", { status: 404 });
}

// One of the pictures that are up, or null. It has to be a JPEG, and a file of
// its own (never a link to one) in a folder that's really inside the assistant's.
async function picture(id, small) {
  const up = pictures(BUILT.home);
  if (!up || !up.shown.some((p) => p.id === id)) return null;
  for (const name of small ? [`${id}.small.jpg`, `${id}.jpg`] : [`${id}.jpg`]) {
    let file;
    try {
      const folder = await fs.promises.realpath(path.join(BUILT.home, up.folder));
      if (!folder.startsWith(`${await fs.promises.realpath(BUILT.home)}/`)) return null;
      file = await fs.promises.open(path.join(folder, name), fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
      const about = await file.stat();
      if (!about.isFile() || about.size > BIGGEST_PICTURE) continue;
      const got = await file.readFile();
      if (got[0] === 0xff && got[1] === 0xd8 && got[2] === 0xff) return got;
    } catch { /* not there at that size */
    } finally {
      await file?.close();
    }
  }
  return null;
}

function closeIn(ses) {
  ses.protocol.handle("orb", page);
  ses.webRequest.onBeforeRequest((d, answer) => answer({ cancel: !d.url.startsWith("orb://app/") }));
  ses.setPermissionRequestHandler((_wc, _what, answer) => answer(false));
  ses.setPermissionCheckHandler(() => false);
  ses.setDevicePermissionHandler(() => false);
  ses.on("will-download", (e) => e.preventDefault());
}

app.on("web-contents-created", (_e, wc) => {
  wc.on("will-navigate", (e) => e.preventDefault());
  wc.on("will-attach-webview", (e) => e.preventDefault());
  wc.setWindowOpenHandler(() => ({ action: "deny" }));
});

// ---- what its page may say (preload.js) ------------------------------------------------------

function from(e, which, page) {
  return Boolean(which) && e.sender === which.webContents && Boolean(e.senderFrame) && e.senderFrame.url === page;
}

function fromTheOrb(e) {
  return from(e, win, PAGE);
}

// Like pointed(), for a button: the pointer has to be in that window.
function within(which) {
  const at = screen.getCursorScreenPoint();
  const b = which.getBounds();
  return at.x >= b.x && at.x <= b.x + b.width && at.y >= b.y && at.y <= b.y + b.height;
}

ipcMain.on("orb-over", (e, over) => {
  if (fromTheOrb(e)) clicksThrough(over !== true);
});

ipcMain.on("orb-move", (e, step) => {
  if (!fromTheOrb(e)) return;
  const at = screen.getCursorScreenPoint();
  const b = win.getBounds();
  if (step === "hold") {
    moving = { x: at.x - b.x, y: at.y - b.y };
  } else if (moving) {
    put({ x: at.x - moving.x, y: at.y - moving.y });
    if (step === "end") {
      moving = null;
      savePlace(onScreen(win.getBounds()));
    }
  }
});

ipcMain.on("orb-talk", (e, step) => {
  if (!fromTheOrb(e)) return;
  if (step === "hold" && !press && !resting.size && pointed()) {
    press = crypto.randomBytes(8).toString("hex");
    since = Date.now();
    leave(true);
    tell();
  } else if (step === "on" && press) {        // only a hold begins one, so one that was ended here stays ended
    leave(true);
  } else if (step === "end") {
    letGo();
  }
});

ipcMain.on("orb-ask", (e, what) => {
  if (!fromTheOrb(e) || !within(win)) return;
  const open = panels.get("conversation");
  if (what !== "chat") ask(what);
  else if (!open) bring("conversation", true);
  else if (open.ready) closePanel("conversation");      // still opening: a second press would close it unseen
});

// The alerts' page has drawn these: [id, which showing of it], and is this high.
ipcMain.on("alert-drawn", (e, drawn, height) => {
  if (!from(e, cards, CARDS_PAGE) || !Array.isArray(drawn) || !Number.isFinite(height)) return;
  cardsHeight = Math.round(Math.min(Math.max(height, 40), CARDS_HEIGHT));
  placeCards();
  if (resting.size || !cards.isVisible()) return;
  for (const { id, go } of alerts) {
    if (!drawn.some((d) => Array.isArray(d) && d[0] === id && d[1] === go)) continue;
    try {
      leaveFile(ALERTS, `${id}.shown`, go);
    } catch (e2) { note(`the assistant couldn't be told an alert is showing (${e2.code || e2.name})`); }
  }
});

ipcMain.on("alert-close", (e, ids) => {
  if (from(e, cards, CARDS_PAGE) && within(cards) && !resting.size && Array.isArray(ids)) ids.forEach(closeAlert);
});

ipcMain.on("installer-high", (e, height) => {
  if (!from(e, install, INSTALL_PAGE) || !Number.isFinite(height)) return;
  installHeight = Math.round(Math.min(Math.max(height, 40), INSTALL_HEIGHT));
  placeCards();
});

ipcMain.on("installer-do", (e, what) => {
  if (!from(e, install, INSTALL_PAGE) || !within(install) || resting.size || !installCard) return;
  if (what === "close") setClosed(installCard.key);
  else start(what);
  lookAtTheInstall();
});

// Setup's page: what was clicked or typed on the screen numbered `n`. It has
// to be the window that's being used, not one left open behind another.
ipcMain.on("setup-do", (e, n, what, words) => {
  if (!setup || !from(e, setup.win, SETUP_PAGE)) return;
  const { now, stopped } = setup;
  const used = setup.win.isFocused() && !resting.size;
  if (used && what === "close") {
    setup.win.close();
  } else if (used && !stopped && now && n === now.n && SETUP_SAYS.includes(what) && typeof words === "string") {
    tellSetup({ n, do: what, words: words.slice(0, MOST_TYPED) });
  } else {
    if (used && stopped && n === -1 && what === "again") askSetup(setup);
    if (!setup.win.isFocused() && !resting.size) bringUp();      // not counted, but the next one will be
    showSetup();                              // or the page would wait for a screen that isn't coming
  }
});

ipcMain.on("setup-drawn", (e, n) => {
  if (setup && from(e, setup.win, SETUP_PAGE) && setup.now && n === setup.now.n && setup.win.isVisible()) {
    tellSetup({ n, do: "drawn" });
  }
});

// A panel's page. It has to be the window that's being used, except for being
// taken hold of, where the pointer has to be in it.
function panelOf(e) {
  return [...panels].find(([which, p]) => from(e, p.win, PANELS[which].page)) || [];
}

// Somebody clicked in that panel or pressed a key in it, just now. macOS never
// says one has the keyboard, even while it's typed in: isFocused() is no use here.
const JUST_NOW_MS = 1000;
function used(p) {
  return !resting.size && (within(p.win) || Math.abs(Date.now() - p.keyAt) < JUST_NOW_MS);
}

ipcMain.on("panel-do", (e, what, words) => {
  const [which, p] = panelOf(e);
  if (!p || !used(p)) return;
  if (what === "close") closePanel(which);
  else if (what === "copy" && typeof words === "string" && words) clipboard.writeText(words.slice(0, MOST_COPIED));
  else if (which === "looks" && what === "back") saveLooks(p, p.was);
  else if (which === "looks" && what === "usual") saveLooks(p, USUAL);
});

// One of the sliders, as it moves and when it's let go (`done`). One that was
// begun in the panel goes on to its end, wherever the pointer goes meanwhile.
ipcMain.on("looks-set", (e, part, value, done) => {
  const [which, p] = panelOf(e);
  if (which !== "looks" || resting.size || !(p.sliding || used(p))) return;
  if (!Object.hasOwn(LIMITS, part) || !Number.isFinite(value)) return;
  p.sliding = done !== true;
  lookLike(fit({ ...how, [part]: value }));
  if (done === true) saveLooks(p, how);
  tell();
});

ipcMain.on("panel-send", (e, words, about, began) => {
  const [which, p] = panelOf(e);
  if (!p || p.sending || !used(p) || typeof words !== "string" || !words.trim()) return;
  sendTyped(which, p, words.trim().slice(0, MOST_TYPED), typeof about === "string" ? about.slice(0, MOST_ABOUT) : "",
    Number.isFinite(began) ? began : 0);
});

// What's in its box and not sent, kept here only, and only while it's needed.
ipcMain.on("panel-draft", (e, words, about, began) => {
  const [which, p] = panelOf(e);
  if (!p || p.sending || typeof words !== "string") return;
  keepDraft(which, words.slice(0, MOST_TYPED), typeof about === "string" ? about.slice(0, MOST_ABOUT) : "",
    Number.isFinite(began) ? began : 0, false);
});

ipcMain.on("panel-hold", (e, how, step) => {
  const [which, p] = panelOf(e);
  if (!p || (how !== "move" && how !== "size")) return;
  const at = screen.getCursorScreenPoint();
  const b = p.win.getBounds();
  if (step === "hold") {
    if (!within(p.win) || resting.size) return;
    p.held = how === "move" ? { how, x: at.x - b.x, y: at.y - b.y } : { how, x: b.width - at.x, y: b.height - at.y };
    lastPanel = which;
  } else if (p.held && p.held.how === how) {
    const to = how === "move" ? { ...b, x: at.x - p.held.x, y: at.y - p.held.y }
      : { ...b, width: Math.max(PANEL_LEAST.width, at.x + p.held.x), height: Math.max(PANEL_LEAST.height, at.y + p.held.y) };
    if (to.x !== b.x || to.y !== b.y || to.width !== b.width || to.height !== b.height) {
      p.moved = true;
      p.win.setBounds(to);
    }
    if (step !== "end") return;
    p.held = null;
    if (p.moved) {                            // a click on its top moves nothing, and it goes on following the orb
      p.moved = false;
      const { x, y, width, height } = fitted(p.win.getBounds());
      keep(which, { width, height, ...(how === "move" || howIsIt(which).at ? { at: { x, y } } : {}) });
      saveKept();
      placePanels();
    }
  }
});

ipcMain.on("panel-drawn", (e, key, go, n) => {
  const [which, p] = panelOf(e);
  if (which === "pictures") return drewPictures(p, key, n);
  const up = which === "document" && !resting.size && p.win.isVisible() ? paper(BUILT.home) : null;
  if (!up || up.key !== key || up.go !== go) return;
  try {
    leaveFile(STATE, "document_drawn.json", JSON.stringify({ key, go, at: Date.now() / 1000 }));
  } catch (e2) { note(`the assistant couldn't be told a document is drawn (${e2.code || e2.name})`); }
});

function drewPictures(p, key, n) {
  const up = pictures(BUILT.home);
  if (resting.size || !p.win.isVisible() || !up || up.key !== key || !Number.isInteger(n)) return;
  if (n < 1 || n > up.shown.length || (picturesDrawn.key === key && n <= picturesDrawn.n)) return;
  picturesDrawn = { key, n };
  try {
    leaveFile(STATE, "pictures_drawn.json", JSON.stringify({ key, drawn: n }));
  } catch (e) { note(`the assistant couldn't be told pictures are drawn (${e.code || e.name})`); }
}

// ---- its menu, on the orb and in the menu bar ----------------------------------------------

// `about`: how things stand, in lines under its name.
function menu(about = []) {
  letGo();
  const hidden = installCard && installClosed.includes(installCard.key) ? installCard : null;
  const shows = (which, its) => (panels.has(which) ? { label: `Hide ${its}`, click: () => closePanel(which) }
    : { label: `Show ${its}`, click: () => bring(which, true) });
  return Menu.buildFromTemplate([
    { label: BUILT.name, enabled: false },
    ...about.map((label) => ({ label, enabled: false })),
    { type: "separator" },
    { label: "Stop", enabled: can.stop, click: () => ask("stop") },
    { label: "Replay", enabled: can.replay, click: () => ask("replay") },
    can.muted ? { label: "Unmute", enabled: can.mute, click: () => ask("unmute") }
      : { label: "Mute", enabled: can.mute, click: () => ask("mute") },
    { type: "separator" },
    shows("conversation", "the conversation"),
    ...(pictures(BUILT.home) ? [shows("pictures", "the pictures")] : []),
    ...(plan(BUILT.home) ? [shows("usage", "the plan meters")] : []),
    { label: "How the orb looks...", click: () => bring("looks", true) },
    { label: setUp(BUILT.home) ? "Change how it's set up..." : "Set it up...",
      enabled: !(installCard && installCard.what === "install" && installCard.state === "working"),
      click: () => openSetup(setUp(BUILT.home) ? "list" : "go") },
    ...(hidden ? [{ label: `${hidden.title}...`, click: () => setClosed("") }] : []),
    { label: "Put the orb back in the corner", click: () => { put(corner()); savePlace(corner()); } },
    { label: "Quit the orb (the assistant keeps running)", click: () => app.quit() },
  ]);
}

ipcMain.on("orb-menu", (e) => {
  if (fromTheOrb(e)) menu().popup({ window: win });
});

function lookAtTheBar() {
  const now = Date.now();
  if (!bar || (now - barAt < ALERTS_MS && now >= barAt)) return;
  barAt = now;
  bar.tell(counts(BUILT.home), BUILT.name);
}

// ---- starting ------------------------------------------------------------------------------------

app.on("window-all-closed", () => app.quit());
app.on("before-quit", () => { quitting = true; letGo(); });
app.on("second-instance", () => { if (win) { put(win.getBounds()); win.showInactive(); } });

app.whenReady().then(() => {
  Menu.setApplicationMenu(null);              // no Cmd-Q for a stray hand to press
  closeIn(session.defaultSession);
  installClosed = [].concat(json(CLOSED).closed || []).slice(0, 4).map(String);
  kept = json(KEPT);
  paperClosed = String(json(path.join(STATE, "document_closed.json")).key || "");
  forgetTyped();
  open();
  try {
    bar = putUp(path.join(__dirname, "trayTemplate.png"), () => menu(inWords(counts(BUILT.home), BUILT.name, plan(BUILT.home))));
  } catch (e) { note(`the menu bar's icon couldn't be put up (${e.message})`); }      // the orb has the same menu
  const again = () => { if (win) { float(); put(win.getBounds()); } };
  for (const change of ["display-added", "display-removed", "display-metrics-changed"]) screen.on(change, again);
  powerMonitor.on("suspend", () => rest("asleep", true));
  powerMonitor.on("resume", () => { wokeAt = Date.now(); again(); rest("asleep", false); });
  powerMonitor.on("lock-screen", () => rest("locked", true));
  powerMonitor.on("unlock-screen", () => { again(); rest("locked", false); });
  powerMonitor.on("user-did-resign-active", () => rest("away", true));
  powerMonitor.on("user-did-become-active", () => { again(); rest("away", false); });
  if (powerMonitor.getSystemIdleState(1) === "locked") rest("locked", true);     // it started behind a locked screen
  beat();
  setInterval(beat, BEAT_MS);
});
