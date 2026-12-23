// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// A made-up Mac for the orb's own files to run in: a clock that moves only when
// it's told to, a folder that's a list, a window, a pointer, and just enough of
// Electron and of a page. test_orb_pages.py puts the real files from orb/ in
// `SOURCES`, runs this in the JavaScript engine macOS comes with, and then asks
// it things. Nothing here is shown, heard or written anywhere.
"use strict";

const HOME = "/home/assistant";
const T0 = 1_700_000_000;                     // seconds
const print = [];                             // whatever was said to the console

// ---- time ------------------------------------------------------------------------

const clock = { now: T0 * 1000, timers: new Map(), last: 0 };
const later = (every) => (fn, ms = 0) => {
  clock.timers.set(++clock.last, { fn, at: clock.now + ms, every: every ? Math.max(1, ms) : 0 });
  return clock.last;
};
const drop = (id) => { clock.timers.delete(id); };
function pass(ms) {
  const end = clock.now + ms;
  for (;;) {
    const due = [...clock.timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
    if (!due) break;
    const [id, t] = due;
    clock.now = Math.max(clock.now, t.at);
    if (t.every) t.at = clock.now + t.every; else drop(id);
    t.fn(clock.now);
  }
  clock.now = end;
}
Date.now = () => clock.now;

// ---- the folder ---------------------------------------------------------------------

const files = new Map();
const links = new Map();                      // a link, and where it really goes
const missing = () => { throw Object.assign(new Error("not there"), { code: "ENOENT" }); };
const fs = {
  full: false,
  readFileSync: (f) => files.get(f) ?? missing(),
  statSync: (f) => ({ size: (files.get(f) ?? missing()).length }),
  existsSync: (f) => files.has(f),
  mkdirSync() {},
  writeFileSync(f, text) {
    if (fs.full) throw Object.assign(new Error("full"), { code: "ENOSPC" });
    files.set(f, text);
  },
  unlinkSync(f) { if (!files.delete(f)) missing(); },
  renameSync(a, b) { files.set(b, files.get(a) ?? missing()); files.delete(a); },
  constants: { O_RDONLY: 0, O_NOFOLLOW: 256 },
  promises: {
    readFile: async (f) => files.get(f) ?? missing(),
    realpath: async (f) => links.get(f) || f,
    open: async (f, how) => {
      const got = files.get(f) ?? missing();
      if (links.has(f) && how & 256) throw Object.assign(new Error("a link"), { code: "ELOOP" });
      return { stat: async () => ({ isFile: () => true, size: got.size || got.length }), readFile: async () => got, close: async () => {} };
    },
  },
  appendFileSync: (f, text) => { files.set(f, (files.get(f) || "") + text); },
  readdirSync: (d) => {
    const there = [...files.keys()].filter((f) => f.startsWith(`${d}/`)).map((f) => f.slice(d.length + 1));
    return there.length ? there : missing();
  },
};
const put = (name, data) => { files.set(`${HOME}/${name}`, typeof data === "string" ? data : JSON.stringify(data)); };
const read = (name) => JSON.parse(files.get(`${HOME}/${name}`) || "null");
const alive = new Set([77]);
const beat = () => put("upkeep/beats/program.json", { at: clock.now / 1000, pid: 77 });
const process = {
  argv: ["orb"], pid: 88, exit() { throw new Error("it left"); },
  kill(pid) { if (!alive.has(pid)) throw Object.assign(new Error("gone"), { code: "ESRCH" }); },
};

// ---- Electron ---------------------------------------------------------------------------

function hears() {
  const on = {};
  const add = (what, fn) => { (on[what] ||= []).push(fn); };
  return { on: add, once: add, say: (what, ...rest) => (on[what] || []).forEach((fn) => fn(...rest)) };
}
const area = { x: 0, y: 25, width: 1440, height: 875 };
const pointer = { x: 0, y: 0 };
const told = [];                              // everything the page was told
const menus = [];
const page = hears();                         // the page's end of what main.js sends
const world = {};                             // what the page was given
const app = { ...hears(), setPath() {}, setName() {}, enableSandbox() {}, requestSingleInstanceLock: () => true,
  whenReady: () => ({ then: (fn) => fn() }), quit: () => app.say("before-quit"), focus() {},
  hides: 0, stuck: false,                     // stuck: it's in front, and no window of its gets the keyboard until it's been out of sight
  hide() { this.hides += 1; this.stuck = false; }, show() { this.shows = (this.shows || 0) + 1; } };
const powerMonitor = { ...hears(), now: "active", getSystemIdleState: () => powerMonitor.now };
const ipcMain = hears();
let theWindow = null;                         // the orb's
const theCards = [];                          // each window made for the alerts
const theInstalls = [];                       // and for the install
const theSetups = [];                         // and for setup
const thePanels = [];                         // and for a panel, the orb's looks included
const trays = [];                             // each icon put in the menu bar
let served = null;                            // main.js's answer to a page that loads something
class Tray {
  constructor(image) { Object.assign(this, hears(), { image, title: "", tip: "" }); trays.push(this); }
  setTitle(t) { this.title = t; this.titles = (this.titles || 0) + 1; }
  setToolTip(t) { this.tip = t; }
  popUpContextMenu(menu) { this.menu = menu.items; }
}
const screens = [{ id: 1, workArea: area }];  // a test may add another
const copied = [];                            // what was put on the clipboard
const edits = [];                             // the usual keys, as the page got them
const appMenus = [];                          // each menu put on the menu bar, null for none
const spawned = [];                           // every program it started: what, its words, how
class BrowserWindow {
  constructor(how) {
    theWindow ||= this;
    this.shown = false;
    this.focused = false;
    Object.assign(this, hears(), { how, bounds: { x: how.x, y: how.y, width: how.width, height: how.height } });
    this.webContents = { ...hears(), forcefullyCrashRenderer: () => this.webContents.say("render-process-gone", {}, { reason: "killed" }),
      ...Object.fromEntries(["copy", "paste", "cut", "selectAll", "undo", "redo"].map((k) => [k, () => { edits.push(k); }])),
      send: (what, now) => {
        if (what === "panel") this.shows = now;
        if (this === theWindow) { told.push(now); page.say(what, {}, now); } else this.page.say(what, {}, now);
      } };
  }
  getBounds() { return { ...this.bounds }; }
  setBounds(b) { this.bounds = b; }
  setIgnoreMouseEvents(through) { this.through = through; }
  loadURL(url) {
    if (url.endsWith("/alert.html")) { theCards.push(this); openCards(this, url); }
    if (url.endsWith("/installer.html")) { theInstalls.push(this); openInstall(this, url); }
    if (url.endsWith("/setup.html")) { if (!theSetups.includes(this)) theSetups.push(this); openSetupPage(this, url); this.say("ready-to-show"); }
    if (url.endsWith("/panel.html")) { thePanels.push(this); openPanelPage(this, url); }
    if (url.endsWith("/looks.html")) { thePanels.push(this); openLooksPage(this, url); }
    this.webContents.say("did-finish-load");
    return { catch() {} };
  }
  isVisible() { return this.shown; }
  destroy() { if (!this.gone) { this.gone = true; this.say("closed"); } }
  close() { this.destroy(); }
  show() { this.shown = true; this.focused = !app.stuck; this.say("focus"); }
  moveTop() { this.tops = (this.tops || 0) + 1; }
  isFocused() { return this.focused && this.how.type !== "panel"; }      // macOS never says one of those is
  setAlwaysOnTop(on) { this.over = on; }
  setVisibleOnAllWorkspaces() {}
  setContentProtection() {}
  showInactive() { this.shown = true; }
}
const FRAME = "orb://app/orb.html";
const say = (what, ...rest) => ipcMain.say(what, { sender: theWindow.webContents, senderFrame: { url: FRAME } }, ...rest);
const electron = {
  Tray, nativeImage: { createFromPath: (f) => ({ isEmpty: () => globalThis.noIcon || false, from: f, setTemplateImage() {} }) },
  app, BrowserWindow, powerMonitor, ipcMain,
  Menu: { setApplicationMenu: (menu) => { appMenus.push(menu && menu.items); },
    buildFromTemplate: (items) => ({ items, popup: () => menus.push(items) }) },
  protocol: { registerSchemesAsPrivileged() {} },
  clipboard: { writeText: (t) => { copied.push(t); } },
  screen: { ...hears(), getPrimaryDisplay: () => screens[0], getAllDisplays: () => screens,
    getDisplayNearestPoint: ({ x, y }) => screens.map((s) => {
      const a = s.workArea;
      return [Math.hypot(x - Math.min(Math.max(x, a.x), a.x + a.width), y - Math.min(Math.max(y, a.y), a.y + a.height)), s];
    }).sort((m, n) => m[0] - n[0])[0][1],
    getCursorScreenPoint: () => ({ ...pointer }) },
  session: { defaultSession: { ...hears(), protocol: { handle: (_what, fn) => { served = fn; } }, webRequest: { onBeforeRequest() {} },
    setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, setDevicePermissionHandler() {} } },
  contextBridge: { exposeInMainWorld: (name, what) => { world[name] = what; } },
  ipcRenderer: { on: page.on, send: say },
};

// ---- the page -------------------------------------------------------------------------------

function element(kind = "") {
  const e = { style: { set: {}, setProperty(k, v) { this.set[k] = v; } }, ...hears(), kind, children: [], attributes: {}, dataset: {}, hidden: false, textContent: "", classes: new Set() };
  e.append = (...them) => { e.children.push(...them); };
  e.prepend = (...them) => { e.children.unshift(...them); };
  e.scrollIntoView = () => {};
  e.closest = (what) => (what === "#buttons" ? "ask" in e.dataset : what.slice(6, -1) in e.dataset) ? e : null;
  e.all = () => e.children.flatMap((c) => [c, ...c.all()]);
  Object.defineProperty(e, "firstElementChild", { get: () => e.children[0] });
  e.addEventListener = e.on;
  e.setAttribute = (k, v) => { e.attributes[k] = v; };
  e.replaceChildren = (...them) => { e.children = them; };
  e.querySelector = () => e.all().find((c) => c.checked) || null;           // the one that's picked, all that's asked for
  e.focus = () => { element.focused = e; };
  e.select = () => {};
  if (kind === "canvas") {                    // every square that's filled, and how
    e.filled = [];
    e.getContext = () => ({ fillStyle: "", fillRect(...at) { e.filled.push([this.fillStyle, ...at]); } });
  }
  if (kind === "img") e.decode = () => (globalThis.broken && e.attributes.src.includes(broken) ? Promise.reject(new Error("no")) : Promise.resolve());
  Object.defineProperty(e, "tagName", { get: () => kind.toUpperCase() });
  e.setPointerCapture = (id) => { e.captured = id; };
  e.classList = { add: (c) => e.classes.add(c), remove: (c) => e.classes.delete(c),
    toggle: (c, on) => (on ? e.classes.add(c) : e.classes.delete(c)) };
  return e;
}
const LOOKS_NOW = { color: 214, clear: 0, speed: 100 };      // as main.js sends them, when nobody has changed anything
const its = (e, kind) => e.all().filter((c) => c.kind === kind);
const parts = { face: element(), words: element(), jobs: element(), orb: element(), stop: element(), replay: element(),
  mute: element() };
const EDGE = 0.29 * 300;
parts.orb.getBoundingClientRect = () => ({ left: 150 - EDGE, top: 150 - EDGE, width: 2 * EDGE, height: 2 * EDGE });
const document = Object.assign(element(), { documentElement: element(), getElementById: (id) => parts[id],
  createElement: element });
const window = element();

// The pointer, at a place in the window.
function point(what, x, y, more = {}) {
  const b = theWindow.getBounds();
  pointer.x = b.x + x;
  pointer.y = b.y + y;
  window.say(what, { isTrusted: true, pointerId: 1, button: 0, buttons: what === "pointerup" ? 0 : 1, ctrlKey: false,
    clientX: x, clientY: y, screenX: pointer.x, screenY: pointer.y, preventDefault() {}, ...more });
}

// As in Electron, the way in between runs before there's any page to find things in.
function notYet(page) {
  const early = {};
  for (const find of ["getElementById", "querySelector", "querySelectorAll"]) {
    if (page[find]) early[find] = (...how) => { if (!page.made) return find === "querySelectorAll" ? [] : null; return page[find](...how); };
  }
  return new Proxy(page, { get: (p, what) => early[what] || p[what] });
}

// The alerts' page: the real way in between, and the real page.
const HIGH = 100;                             // each card is this high
function openCards(which, url) {
  const inside = hears();
  const list = element();
  list.getBoundingClientRect = () => ({ height: which.high ?? list.children.length * HIGH });
  const its = {};
  const its_window = element();
  const its_document = { createElement: (kind) => {
    const e = element(kind);
    e.getBoundingClientRect = () => ({ top: list.children.indexOf(e) * HIGH });
    return e;
  }, getElementById: () => list, querySelectorAll: () => list.children.filter((c) => "alert" in c.dataset) };
  const send = (what, ...rest) => ipcMain.say(what, { sender: which.webContents, senderFrame: { url } }, ...rest);
  Object.assign(which, { page: inside, list, inside: its_window });
  run(SOURCES["preload.js"], { window: its_window, document: notYet(its_document), location: { pathname: url.slice("orb://app".length) },
    require: () => ({ contextBridge: { exposeInMainWorld: (name, what) => { its[name] = what; } },
      ipcRenderer: { on: inside.on, send } }) });
  its_document.made = true;
  run(SOURCES["alert.js"], { document: its_document, assistant: its.assistant });
}
const cardsNow = () => theCards.filter((c) => !c.gone).at(-1) || null;

// The install's page, the same way.
function openInstall(which, url) {
  const inside = hears();
  const cards = element();
  const bits = { cards, what: element(), foot: element() };
  cards.getBoundingClientRect = () => ({ height: 40 + 20 * bits.what.all().length });
  const its = {};
  const its_window = element();
  const its_document = { createElement: element, getElementById: (id) => bits[id] };
  const send = (what, ...rest) => ipcMain.say(what, { sender: which.webContents, senderFrame: { url } }, ...rest);
  Object.assign(which, { page: inside, bits, inside: its_window });
  run(SOURCES["preload.js"], { window: its_window, document: notYet(its_document), location: { pathname: url.slice("orb://app".length) },
    require: () => ({ contextBridge: { exposeInMainWorld: (name, what) => { its[name] = what; } },
      ipcRenderer: { on: inside.on, send } }) });
  its_document.made = true;
  run(SOURCES["installer.js"], { document: its_document, assistant: its.assistant });
}
const installNow = () => theInstalls.filter((c) => !c.gone).at(-1) || null;
function clickInstall(text, more = {}) {
  const c = installNow();
  const target = c.bits.foot.children.find((e) => e.textContent === text);
  Object.assign(pointer, { x: c.bounds.x + 10, y: c.bounds.y + 10 }, more.at);
  c.inside.say("click", { isTrusted: true, target, ...more });
}

// Setup's page, the same way. What the program behind it says goes in by asks().
function openSetupPage(which, url) {
  const inside = hears();
  const bits = { title: element("h1"), at: element("p"), main: element("main"), buttons: element("footer") };
  const its = {};
  const its_window = element();
  const all = () => Object.values(bits).flatMap((b) => [b, ...b.all()]);
  const its_document = { createElement: element, documentElement: element(), querySelector: () => bits.main.querySelector(),
    getElementById: (id) => bits[id] || all().find((e) => e.id === id) || null };
  const send = (what, ...rest) => ipcMain.say(what, { sender: which.webContents, senderFrame: { url } }, ...rest);
  Object.assign(which, { page: inside, bits, inside: its_window, root: its_document.documentElement });
  run(SOURCES["preload.js"], { window: its_window, document: notYet(its_document), location: { pathname: url.slice("orb://app".length) },
    require: () => ({ contextBridge: { exposeInMainWorld: (name, what) => { its[name] = what; } },
      ipcRenderer: { on: inside.on, send } }) });
  its_document.made = true;
  run(SOURCES["setup.js"], { document: its_document, assistant: its.assistant });
}
const setupNow = () => theSetups.filter((c) => !c.gone).at(-1) || null;
const behind = () => spawned.filter((s) => s[1][1] === "assistant.setup_window").at(-1).at(-1);      // its program
function asks(now, forMs = 500) {              // the program shows a screen, and it's been up this long
  behind().stdout.say("data", `${JSON.stringify({ step: "", of: 12, at: 0, said: [], question: null, lines: [], heard: "", again: false, playing: "", ...now })}\n`);
  pass(forMs);
}
function clickSetup(text, more = {}) {
  const { bits, inside } = setupNow();
  const target = [...bits.buttons.children, ...bits.main.all()].find((e) => e.kind === "button" && e.textContent === text);
  inside.say("click", { isTrusted: true, target, ...more });
}
const heard = () => behind().said.join("").split("\n").filter(Boolean).map((l) => JSON.parse(l));

// A panel's page, the same way. Its date is the made-up Mac's.
class Today extends Date { constructor(...when) { super(...(when.length ? when : [clock.now])); } }
function openPanelPage(which, url) {
  const inside = hears();
  const bits = Object.fromEntries(["title", "what", "doing", "about", "quote", "drop", "field", "send", "top", "grip", "copy", "close"]
    .map((id) => [id, element()]));
  Object.assign(bits.field, { value: "", readOnly: false });
  Object.assign(bits.what, { scrollTop: 0, clientHeight: 100 });
  Object.defineProperty(bits.what, "scrollHeight", { get: () => 50 * bits.what.children.length });
  Object.defineProperty(bits.what, "innerText", { get: () => bits.what.all().map((e) => e.textContent).filter(Boolean).join("\n") });
  bits.top.dataset.hold = "move";
  bits.grip.dataset.hold = "size";
  for (const b of ["send", "copy", "close"]) bits[b].dataset.do = b;
  const its = {};
  const its_window = element();
  const root = element();
  const its_document = { createElement: element, createElementNS: (_where, kind) => element(kind), documentElement: root,
    getElementById: (id) => bits[id], querySelectorAll: () => bits.what.all().filter((c) => c.kind === "img") };        // the pictures, all that's asked for
  const send = (what, ...rest) => ipcMain.say(what, { sender: which.webContents, senderFrame: { url } }, ...rest);
  Object.assign(which, { page: inside, bits, inside: its_window, root, picked: "" });
  run(SOURCES["preload.js"], { window: its_window, document: notYet(its_document), location: { pathname: url.slice("orb://app".length) },
    getSelection: () => which.picked,
    require: () => ({ contextBridge: { exposeInMainWorld: (name, what) => { its[name] = what; } },
      ipcRenderer: { on: inside.on, send } }) });
  its_document.made = true;
  run(`${SOURCES["cards.js"]}\n${SOURCES["panel.js"]}`, { document: its_document, assistant: its.assistant, Date: Today });
}

// The page for the orb's looks, the same way.
function openLooksPage(which, url) {
  const inside = hears();
  const parts = ["color", "size", "clear", "speed"];
  const bits = Object.fromEntries([...parts, ...parts.map((p) => `${p}-is`), "trouble", "back", "usual", "close", "top"].map((id) => [id, element()]));
  for (const p of parts) bits[p].dataset.look = p;
  for (const b of ["back", "usual", "close"]) bits[b].dataset.do = b;
  bits.top.dataset.hold = "move";
  const its = {};
  const its_window = element();
  const root = element();
  const its_document = { documentElement: root, getElementById: (id) => bits[id] };
  const send = (what, ...rest) => ipcMain.say(what, { sender: which.webContents, senderFrame: { url } }, ...rest);
  Object.assign(which, { page: inside, bits, inside: its_window, root });
  run(SOURCES["preload.js"], { window: its_window, document: notYet(its_document), location: { pathname: url.slice("orb://app".length) },
    require: () => ({ contextBridge: { exposeInMainWorld: (name, what) => { its[name] = what; } },
      ipcRenderer: { on: inside.on, send } }) });
  its_document.made = true;
  run(SOURCES["looks.js"], { document: its_document, assistant: its.assistant });
}
const slide = (p, part, value) => {           // one of its sliders is moved, and still held
  p.bits[part].value = String(value);
  p.bits[part].say("input", {});
  p.inside.say("input", { isTrusted: true, target: p.bits[part] });
};
const letSlide = (p, part, what = "change") => p.inside.say(what, { isTrusted: true, target: p.bits[part] });
const panel = (which) => thePanels.find((p) => !p.gone && p.shows && p.shows.which === which) || null;
const use = (p) => {                          // the pointer over it, and pressed
  const b = p.getBounds();
  Object.assign(pointer, { x: b.x + b.width / 2, y: b.y + b.height / 2 });
  p.webContents.say("before-mouse-event", {}, { type: "mouseDown" });
};
const clickPanel = (p, target, more = {}) => {
  target.say("click", {});                    // what the page itself does about it comes first
  p.inside.say("click", { isTrusted: true, target, ...more });
};
const type = (p, text, over = false) => {     // `over`: with everything in the box picked first
  const { field } = p.bits;
  Object.assign(field, { selectionStart: over ? 0 : field.value.length, selectionEnd: field.value.length });
  p.inside.say("beforeinput", { isTrusted: true, target: field });
  field.value = text;
  p.inside.say("input", { isTrusted: true, target: field });
};
const key = (p, k, more = {}) => {
  p.webContents.say("before-input-event", { preventDefault() {} }, { type: "keyDown", key: k });
  p.inside.say("keydown", { isTrusted: true, key: k, target: p.bits.field, preventDefault() {}, ...more });
};
const typedFiles = () => [...files.keys()].filter((f) => f.startsWith(`${HOME}/state/typed/`));
function drag(p, target, dx, dy) {            // takes hold of it, moves it, lets go
  const at = (what, buttons) => p.inside.say(what, { isTrusted: true, target, pointerId: 3, button: 0, buttons });
  const b = p.getBounds();
  Object.assign(pointer, target === p.bits.grip ? { x: b.x + b.width - 2, y: b.y + b.height - 2 } : { x: b.x + 20, y: b.y + 10 });
  at("pointerdown", 1);
  pointer.x += dx;
  pointer.y += dy;
  at("pointermove", 1);
  at("pointerup", 0);
}

// A click on the button in the alerts' window with that text.
function clickCard(text, more = {}) {
  const c = cardsNow();
  const target = c.list.all().find((e) => e.kind === "button" && e.textContent === text);
  Object.assign(pointer, { x: c.bounds.x + 10, y: c.bounds.y + 10 }, more.at);
  c.inside.say("click", { isTrusted: true, target, ...more });
}

// ---- running the real files ---------------------------------------------------------------------

const GIVEN = {
  setTimeout: later(false), setInterval: later(true), clearTimeout: drop, clearInterval: drop,
  requestAnimationFrame: (fn) => later(false)(fn, 16), cancelAnimationFrame: drop,
  URL: class { constructor(u) { const [, host, path_] = /^orb:\/\/([^/]*)(\/.*)$/.exec(u); Object.assign(this, { host, pathname: path_ }); } },
  Response: class { constructor(body, how = {}) { Object.assign(this, { body, status: how.status || 200, headers: how.headers || {} }); } },
  matchMedia: () => ({ matches: false }), console: { warn: (t) => { print.push(t); } },
};

function run(source, given = {}, gives = "") {
  const all = { ...GIVEN, ...given };
  return new Function(...Object.keys(all), `${source}\n${gives}`)(...Object.values(all));
}

const paths = { sep: "/", join: (...p) => p.join("/") };
const state = () => {
  const module = { exports: {} };
  run(SOURCES["state.js"], { module, process, require: (what) => ({ fs, os, path: paths })[what] });
  return module.exports;
};
const tray = () => {
  const module = { exports: {} };
  run(SOURCES["tray.js"], { module, require: () => electron });
  return module.exports;
};
const os = { tmpdir: () => "/tmp", homedir: () => "/home", userInfo: () => ({ homedir: "/home", username: "sam" }) };
let holds = 0;
function start() {                            // main.js, its window, and the way between it and the page
  files.set("/orb/built.json", JSON.stringify({ name: "Juniper", home: HOME, folder: "/home/assistant-app", second: globalThis.SECOND || false }));
  const crypto = { randomBytes: () => ({ toString: () => `hold${++holds}` }),
    createHash: () => ({ update: (t) => ({ digest: () => `sum of ${t}` }) }) };
  const child_process = { spawn: (...how) => {
    const child = { ...hears(), said: [], unref() {},
      stdin: { ...hears(), write: (t) => { child.said.push(t); }, end: () => { child.hungUp = true; } },
      stdout: { ...hears(), setEncoding() {}, destroy: () => { child.unheard = true; } } };
    if (globalThis.noPipes) child.stdin = child.stdout = undefined;
    spawned.push([...how, child]);
    return child;
  } };
  const built = { fs, path: paths, electron, "./state.js": state(), "./tray.js": tray(), crypto, os, child_process };
  run(SOURCES["main.js"], { require: (what) => built[what], __dirname: "/orb", process });
  run(SOURCES["preload.js"], { require: (what) => built[what], window, document, location: { pathname: "/orb.html" } });
}

globalThis.devicePixelRatio = 2;
const face = () => run(`${SOURCES["noise.js"]}\n${SOURCES["face.js"]}`, {},
  "return { Face, LOOKS, net, ring, turned, loudness };");

// A graphics card that only takes notes, and knows which names each program has.
function card() {
  const seen = { drawn: 0, set: [], wrong: [] };
  const uniforms = (text) => [...text.matchAll(/uniform (\w+) ([^;]+);/g)].flatMap(([, type, names]) =>
    names.split(",").map((n) => ({ type, name: n.trim() })));
  const bare = (name) => name.replace(/\[\d+\]/, "");
  let using = null;
  const known = {
    createShader: () => ({}), createProgram: () => ({ text: "" }), shaderSource: (s, t) => { s.text = t; },
    attachShader: (p, s) => { p.text += s.text; },
    getProgramParameter: (p, what) => (what === "ACTIVE_UNIFORMS" ? uniforms(p.text).length : true),
    getActiveUniform: (p, i) => ({ name: uniforms(p.text)[i].name.replace(/\[\d+\]/, "[0]") }),    // as the real one says it
    getUniformLocation: (p, name) => ({ p, name }),
    useProgram: (p) => { using = p; }, createVertexArray: () => ({}), createBuffer: () => ({}),
    drawArrays: () => { seen.drawn++; }, drawArraysInstanced: () => { seen.drawn++; },
  };
  const takes = { uniform1f: "float", uniform1i: "int", uniform1fv: "float", uniform3fv: "vec3", uniformMatrix3fv: "mat3" };
  const gl = new Proxy({}, { get: (_t, what) => {
    if (known[what]) return known[what];
    if (takes[what]) {
      return (at, ...v) => {
        const is = at && uniforms(at.p.text).find((u) => bare(u.name) === at.name);
        const numbers = v.flatMap((n) => (typeof n === "boolean" ? [] : n && n.length !== undefined ? [...n] : [n]));
        if (!is || is.type !== takes[what] || at.p !== using || !numbers.every(Number.isFinite)) seen.wrong.push([what, at && at.name, v]);
        seen.set.push(at && at.name);
      };
    }
    return /^[A-Z]/.test(String(what)) ? what : () => {};
  } });
  return { seen, canvas: { clientWidth: 300, width: 0, height: 0, getContext: () => gl } };
}
