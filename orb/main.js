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
//     too (ask.json, which orb_controls.py reads).
//   - An alert shows on a card beside the orb, in a second window that's only
//     there while there is one. The assistant leaves them in orb/alerts; the
//     orb says which are on the screen and which were closed. If it doesn't,
//     the assistant uses macOS's own notifications instead.
//   - It beats every ten seconds (beat.json), so the assistant knows whether
//     it's up and could be seen, and the watch for dead lines whether it hangs.
"use strict";

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const { app, BrowserWindow, Menu, ipcMain, powerMonitor, protocol, screen, session } = require("electron");
const { look, json, NOTHING } = require("./state.js");

const WIDTH = 300;                            // the orb and its rings are this wide and this high
const HEIGHT = 384;                           // with room for the words and three jobs under it (orb.css)
const HOLD = 0.29 * WIDTH;                    // from the orb's middle to its edge, as in orb.css
const MARGIN = 32;
const PAGE = "orb://app/orb.html";
const CARDS_WIDTH = 300;                      // the alerts' window; as high as what's in it, up to a limit
const CARDS_HEIGHT = 420;
const CARDS_GAP = 8;
const CARDS_PAGE = "orb://app/alert.html";
const PAGES = {                               // everything a page may load, and what each one is
  "orb.html": "text/html; charset=utf-8",
  "orb.css": "text/css; charset=utf-8",
  "orb.js": "text/javascript; charset=utf-8",
  "face.js": "text/javascript; charset=utf-8",
  "noise.js": "text/javascript; charset=utf-8",
  "alert.html": "text/html; charset=utf-8",
  "alert.css": "text/css; charset=utf-8",
  "alert.js": "text/javascript; charset=utf-8",
};
const POLICY = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
  + "connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
const RELOADS = 3;                            // this many close together is a real fault, so it waits longer
const RELOADS_IN_MS = 5 * 60 * 1000;
const LOOK_MS = 200;                          // how often it looks at what the assistant is doing
const LOOK_FAST_MS = 66;                      // and while there's a voice to move with, or it's held
const ALERTS_MS = 500;                        // how often it looks for alerts; the assistant waits 4 seconds
const CARDS_AGAIN_MS = 10000;                 // if their window breaks
const MOST_ALERTS = 20;
const BEAT_MS = 10000;                        // orb_controls.py takes one 30 seconds old for a stopped orb

// Written by orb_build.py: {"name", "home"}.
const BUILT = JSON.parse(fs.readFileSync(path.join(__dirname, "built.json"), "utf8"));
const FOLDER = path.join(BUILT.home, "orb", "window");

let win = null;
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
  return { x: a.x + a.width - WIDTH - MARGIN, y: a.y + MARGIN };
}

// The nearest place to `at` where all of it is on a screen.
function onScreen(at) {
  const a = screen.getDisplayNearestPoint({ x: at.x + WIDTH / 2, y: at.y + HEIGHT / 2 }).workArea;
  return {
    x: Math.round(Math.min(Math.max(at.x, a.x), Math.max(a.x, a.x + a.width - WIDTH))),
    y: Math.round(Math.min(Math.max(at.y, a.y), Math.max(a.y, a.y + a.height - HEIGHT))),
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
  if (win) win.setBounds({ ...onScreen(at), width: WIDTH, height: HEIGHT });
  placeCards();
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
  const now = { at: Date.now() / 1000, pid: process.pid, seen: Boolean(win) && !resting.size };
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
  return Math.hypot(at.x - (b.x + WIDTH / 2), at.y - (b.y + WIDTH / 2)) <= HOLD + 8;
}

// ---- showing what the assistant is doing ------------------------------------------------

function tell() {
  clearTimeout(looking);
  if (!win) return;
  if (!resting.size) lookForAlerts();
  const held = press ? (Date.now() - since) / 1000 : null;
  const seen = resting.size ? { mood: "rest", words: "", wave: null, jobs: [], can: NOTHING }
    : look(BUILT.home, BUILT.name, held, Date.now() / 1000, alerts.some((a) => !a.gentle));
  can = seen.can;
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
  alertsAt = 0;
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

// Beside the orb, on the side with room for it.
function placeCards() {
  if (!cards || !win) return;
  const b = win.getBounds();
  const a = screen.getDisplayNearestPoint({ x: b.x + WIDTH / 2, y: b.y + HEIGHT / 2 }).workArea;
  const left = b.x - CARDS_WIDTH - CARDS_GAP;
  const x = left >= a.x ? left : Math.min(b.x + WIDTH + CARDS_GAP, a.x + a.width - CARDS_WIDTH);
  const y = Math.max(a.y, Math.min(b.y, a.y + a.height - cardsHeight));
  cards.setBounds({ x: Math.round(x), y: Math.round(y), width: CARDS_WIDTH, height: cardsHeight });
}

function openCards() {
  const mine = makeWindow({ x: 0, y: 0, width: CARDS_WIDTH, height: cardsHeight });
  cards = mine;
  cardsReady = false;
  cardsShown = "";
  placeCards();
  const broke = (why) => {
    note(`the alerts' window is gone (${why})`);
    cardsNotBefore = Date.now() + CARDS_AGAIN_MS;
    mine.destroy();
  };
  mine.webContents.on("render-process-gone", (_e, d) => broke(d.reason));
  mine.on("closed", () => { if (cards === mine) cards = null; });
  mine.webContents.on("did-finish-load", () => {
    if (cards !== mine) return;
    mine.showInactive();                      // empty and see-through until it's told what to show
    cardsReady = true;
    alertsAt = 0;
    lookForAlerts();
  });
  mine.loadURL(CARDS_PAGE).catch((e) => { if (cards === mine) broke(e.code || e.name); });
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

// ---- the window --------------------------------------------------------------------

function clicksThrough(through) {
  if (win) win.setIgnoreMouseEvents(through, { forward: true });   // forward: it still hears the pointer come back
}

function float() {
  for (const w of [win, cards]) {
    if (!w) continue;
    w.setAlwaysOnTop(true, "floating");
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

function makeWindow(where) {
  const made = new BrowserWindow({
    ...where,
    title: BUILT.name,
    type: "panel",                            // a click on it doesn't take you out of what you're typing in
    transparent: true,
    frame: false,
    hasShadow: false,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    acceptFirstMouse: true,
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
  made.setAlwaysOnTop(true, "floating");
  made.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
  made.on("unresponsive", () => made.webContents.forcefullyCrashRenderer());   // then it's gone, and opened again
  made.on("page-title-updated", (e) => e.preventDefault());
  return made;
}

function open() {
  win = makeWindow({ ...onScreen(savedPlace()), width: WIDTH, height: HEIGHT });
  win.webContents.on("render-process-gone", (_e, d) => pageGone(d.reason));
  win.on("closed", () => { letGo(); win = null; if (cards) cards.destroy(); });
  win.webContents.on("did-finish-load", () => { shown = ""; tell(); });      // a new page knows nothing yet
  win.once("ready-to-show", () => win.showInactive());
  load();
}

// ---- keeping it closed in --------------------------------------------------------------

async function page(request) {
  const url = new URL(request.url);
  const name = url.pathname.slice(1);
  if (request.method !== "GET" || url.host !== "app" || !Object.hasOwn(PAGES, name)) {
    return new Response("", { status: 404 });
  }
  return new Response(await fs.promises.readFile(path.join(__dirname, name)), {
    headers: { "content-type": PAGES[name], "content-security-policy": POLICY, "x-content-type-options": "nosniff" },
  });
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
  if (fromTheOrb(e) && within(win)) ask(what);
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

ipcMain.on("orb-menu", (e) => {
  if (!fromTheOrb(e)) return;
  letGo();
  Menu.buildFromTemplate([
    { label: BUILT.name, enabled: false },
    { type: "separator" },
    { label: "Stop", enabled: can.stop, click: () => ask("stop") },
    { label: "Replay", enabled: can.replay, click: () => ask("replay") },
    can.muted ? { label: "Unmute", enabled: can.mute, click: () => ask("unmute") }
      : { label: "Mute", enabled: can.mute, click: () => ask("mute") },
    { type: "separator" },
    { label: "Put the orb back in the corner", click: () => { put(corner()); savePlace(corner()); } },
    { label: "Quit the orb (the assistant keeps running)", click: () => app.quit() },
  ]).popup({ window: win });
});

// ---- starting ------------------------------------------------------------------------------------

app.on("window-all-closed", () => app.quit());
app.on("before-quit", letGo);
app.on("second-instance", () => { if (win) { put(win.getBounds()); win.showInactive(); } });

app.whenReady().then(() => {
  Menu.setApplicationMenu(null);              // no Cmd-Q for a stray hand to press
  closeIn(session.defaultSession);
  open();
  const again = () => { if (win) { float(); put(win.getBounds()); } };
  for (const change of ["display-added", "display-removed", "display-metrics-changed"]) screen.on(change, again);
  powerMonitor.on("suspend", () => rest("asleep", true));
  powerMonitor.on("resume", () => { again(); rest("asleep", false); });
  powerMonitor.on("lock-screen", () => rest("locked", true));
  powerMonitor.on("unlock-screen", () => { again(); rest("locked", false); });
  powerMonitor.on("user-did-resign-active", () => rest("away", true));
  powerMonitor.on("user-did-become-active", () => { again(); rest("away", false); });
  if (powerMonitor.getSystemIdleState(1) === "locked") rest("locked", true);     // it started behind a locked screen
  beat();
  setInterval(beat, BEAT_MS);
});
