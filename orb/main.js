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
//   - While the assistant is being installed, or the orb is getting its new
//     name, a card says how far it is, in a third window of the same kind.
//   - Setup has a window of its own, an ordinary one that's typed in. It opens
//     only when somebody clicks the button for it on that card, or its line in
//     the orb's menu. The program behind it (setup_window.py) asks the
//     questions and checks the answers; the orb only shows the one and passes
//     on the other, and keeps neither.
//   - Those two are the only programs it starts, install_steps.py with one of
//     two words and setup_window.py, and only for a click. Where they are was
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
const { app, BrowserWindow, Menu, ipcMain, powerMonitor, protocol, screen, session } = require("electron");
const { look, card, json, setUp, setupLine, NOTHING } = require("./state.js");

const WIDTH = 300;                            // the orb and its rings are this wide and this high
const HEIGHT = 384;                           // with room for the words and three jobs under it (orb.css)
const HOLD = 0.29 * WIDTH;                    // from the orb's middle to its edge, as in orb.css
const MARGIN = 32;
const PAGE = "orb://app/orb.html";
const CARDS_WIDTH = 300;                      // the alerts' window; as high as what's in it, up to a limit
const CARDS_HEIGHT = 420;
const CARDS_GAP = 8;
const CARDS_PAGE = "orb://app/alert.html";
const INSTALL_HEIGHT = 520;
const INSTALL_PAGE = "orb://app/installer.html";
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
const MAY_START = {                           // the only programs, and the words each is given
  again: ["assistant.install_steps", "again"],
  rename: ["assistant.install_steps", "rename"],
  setup: ["assistant.setup_window"],
};
const SETUP_SAYS = ["answer", "later", "open", "go", "list", "again", "say", "play", "stop"];      // what may be clicked there
const SETUP_PAGE_DRAWS = 2;                   // which of setup_window.py's screens this orb can draw (PAGE there)
const MOST_TYPED = 4000;                      // letters in one answer (setup_window.py, MOST)
const MOST_SAID = 1024 * 1024;                // from setup's program at once; one screen of it is a few thousand
const STARTING_MS = 15000;                    // how long its button rests; by then the card says how it went
const WOKE_MS = 15000;                        // after a sleep, everything the assistant left is old
const BEAT_MS = 10000;                        // orb_controls.py takes one 30 seconds old for a stopped orb

// Written by orb_build.py: {"name", "home", "folder", "second"}.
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
let install = null;                           // the install's window, while its card is up
let installReady = false;
let installShown = "";
let installNotBefore = 0;
let installHeight = 40;
let installCard = null;                       // what's on it, or would be if it hadn't been closed
let installClosed = [];                       // the keys of the last few that were
let started = null;                           // {at, key, failed}: the button on it was just clicked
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
  if (!resting.size) {
    lookForAlerts();
    lookAtTheInstall();
  }
  const held = press ? (Date.now() - since) / 1000 : null;
  const seen = resting.size ? { mood: "rest", words: "", wave: null, jobs: [], can: NOTHING }
    : look(BUILT.home, BUILT.name, held, Date.now() / 1000, alerts.some((a) => !a.gentle), justWoke());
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

// Beside the orb, on the side with room for it. The install's goes under the
// alerts, or past them if it wouldn't fit there and there's room.
function placeCards() {
  if (!win || !(cards || install)) return;
  const b = win.getBounds();
  const a = screen.getDisplayNearestPoint({ x: b.x + WIDTH / 2, y: b.y + HEIGHT / 2 }).workArea;
  const left = b.x - CARDS_WIDTH - CARDS_GAP;
  let x = left >= a.x ? left : Math.min(b.x + WIDTH + CARDS_GAP, a.x + a.width - CARDS_WIDTH);
  let top = b.y;
  const set = (which, height) => {
    const y = Math.max(a.y, Math.min(top, a.y + a.height - height));
    which.setBounds({ x: Math.round(x), y: Math.round(y), width: CARDS_WIDTH, height });
    return y + height + CARDS_GAP;
  };
  if (cards) top = set(cards, cardsHeight);
  if (!install) return;
  if (cards && top + installHeight > a.y + a.height) {
    const past = x < b.x ? [x - CARDS_WIDTH - CARDS_GAP, b.x + WIDTH + CARDS_GAP] : [x + CARDS_WIDTH + CARDS_GAP];
    const room = past.find((at) => at >= a.x && at + CARDS_WIDTH <= a.x + a.width);
    if (room !== undefined) [x, top] = [room, b.y];
  }
  set(install, installHeight);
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

// `want`: "go" for setup itself, "list" for what can be changed. Only ever
// from a click: on the card, on the menu, or on this window's own Try again.
function openSetup(want) {
  if (resting.size || !win) return;
  if (setup) {
    setup.win.show();
    app.focus({ steal: true });
    return;
  }
  const b = win.getBounds();
  const a = screen.getDisplayNearestPoint({ x: b.x + WIDTH / 2, y: b.y + HEIGHT / 2 }).workArea;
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
  mine.win.on("closed", () => {
    hangUp(mine);
    if (setup === mine) setup = null;
    Menu.setApplicationMenu(null);
    lookAtTheInstall();
  });
  mine.win.once("ready-to-show", () => { mine.win.show(); app.focus({ steal: true }); });
  // Pasting takes a menu that has it, even where no menu shows.
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: BUILT.name, submenu: [{ label: "Close setup", accelerator: "Command+W", click: () => mine.win.close() }] },
    { label: "Edit", submenu: [{ role: "undo" }, { role: "redo" }, { type: "separator" }, { role: "cut" }, { role: "copy" },
      { role: "paste" }, { role: "selectAll" }] },
  ]));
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

function float() {
  for (const w of [win, cards, install]) {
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
  win = makeWindow({ ...onScreen(savedPlace()), width: WIDTH, height: HEIGHT });
  win.webContents.on("render-process-gone", (_e, d) => pageGone(d.reason));
  win.on("closed", () => { letGo(); win = null; for (const w of [cards, install, setup && setup.win]) if (w) w.destroy(); });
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
    showSetup();                              // or the page would wait for a screen that isn't coming
  }
});

ipcMain.on("setup-drawn", (e, n) => {
  if (setup && from(e, setup.win, SETUP_PAGE) && setup.now && n === setup.now.n && setup.win.isVisible()) {
    tellSetup({ n, do: "drawn" });
  }
});

ipcMain.on("orb-menu", (e) => {
  if (!fromTheOrb(e)) return;
  letGo();
  const hidden = installCard && installClosed.includes(installCard.key) ? installCard : null;
  Menu.buildFromTemplate([
    { label: BUILT.name, enabled: false },
    { type: "separator" },
    { label: "Stop", enabled: can.stop, click: () => ask("stop") },
    { label: "Replay", enabled: can.replay, click: () => ask("replay") },
    can.muted ? { label: "Unmute", enabled: can.mute, click: () => ask("unmute") }
      : { label: "Mute", enabled: can.mute, click: () => ask("mute") },
    { type: "separator" },
    { label: setUp(BUILT.home) ? "Change how it's set up..." : "Set it up...",
      enabled: !(installCard && installCard.what === "install" && installCard.state === "working"),
      click: () => openSetup(setUp(BUILT.home) ? "list" : "go") },
    ...(hidden ? [{ label: `${hidden.title}...`, click: () => setClosed("") }] : []),
    { label: "Put the orb back in the corner", click: () => { put(corner()); savePlace(corner()); } },
    { label: "Quit the orb (the assistant keeps running)", click: () => app.quit() },
  ]).popup({ window: win });
});

// ---- starting ------------------------------------------------------------------------------------

app.on("window-all-closed", () => app.quit());
app.on("before-quit", () => { quitting = true; letGo(); });
app.on("second-instance", () => { if (win) { put(win.getBounds()); win.showInactive(); } });

app.whenReady().then(() => {
  Menu.setApplicationMenu(null);              // no Cmd-Q for a stray hand to press
  closeIn(session.defaultSession);
  installClosed = [].concat(json(CLOSED).closed || []).slice(0, 4).map(String);
  open();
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
