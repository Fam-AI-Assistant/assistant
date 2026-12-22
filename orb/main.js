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
"use strict";

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const { app, BrowserWindow, Menu, ipcMain, powerMonitor, protocol, screen, session } = require("electron");
const { look } = require("./state.js");

const WIDTH = 300;                            // the orb and its rings are this wide and this high
const HEIGHT = 384;                           // with room for the words and three jobs under it (orb.css)
const HOLD = 0.29 * WIDTH;                    // from the orb's middle to its edge, as in orb.css
const MARGIN = 32;
const PAGE = "orb://app/orb.html";
const PAGES = {                               // everything a page may load, and what each one is
  "orb.html": "text/html; charset=utf-8",
  "orb.css": "text/css; charset=utf-8",
  "orb.js": "text/javascript; charset=utf-8",
  "face.js": "text/javascript; charset=utf-8",
  "noise.js": "text/javascript; charset=utf-8",
};
const POLICY = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
  + "connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
const RELOADS = 3;                            // this many close together is a real fault, so it waits longer
const RELOADS_IN_MS = 5 * 60 * 1000;
const LOOK_MS = 200;                          // how often it looks at what the assistant is doing
const LOOK_FAST_MS = 66;                      // and while there's a voice to move with, or it's held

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
}

// ---- holding it to talk --------------------------------------------------------------

const STATE = path.join(BUILT.home, "state");

function leave(down) {
  const file = path.join(STATE, "talk.json");
  const part = path.join(STATE, `.talk.json.${press}`);
  try {
    fs.mkdirSync(STATE, { recursive: true, mode: 0o700 });
    fs.writeFileSync(part, JSON.stringify({ id: press, down, ts: Date.now() / 1000 }), { mode: 0o600 });
    fs.renameSync(part, file);                // whole or not at all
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
  const held = press ? (Date.now() - since) / 1000 : null;
  const seen = resting.size ? { mood: "rest", words: "", wave: null, jobs: [] } : look(BUILT.home, BUILT.name, held);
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
  tell();
}

// ---- the window --------------------------------------------------------------------

function clicksThrough(through) {
  if (win) win.setIgnoreMouseEvents(through, { forward: true });   // forward: it still hears the pointer come back
}

function float() {
  if (!win) return;
  win.setAlwaysOnTop(true, "floating");
  win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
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

function open() {
  win = new BrowserWindow({
    ...onScreen(savedPlace()),
    width: WIDTH,
    height: HEIGHT,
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
  win.setContentProtection(true);
  float();
  win.webContents.on("render-process-gone", (_e, d) => pageGone(d.reason));
  win.on("unresponsive", () => win.webContents.forcefullyCrashRenderer());   // then it's gone, as above
  win.on("page-title-updated", (e) => e.preventDefault());
  win.on("closed", () => { letGo(); win = null; });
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

function fromTheOrb(e) {
  return win && e.sender === win.webContents && e.senderFrame && e.senderFrame.url === PAGE;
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

ipcMain.on("orb-menu", (e) => {
  if (!fromTheOrb(e)) return;
  letGo();
  Menu.buildFromTemplate([
    { label: BUILT.name, enabled: false },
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
});
