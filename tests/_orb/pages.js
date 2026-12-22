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
    if (t.every) t.at += t.every; else drop(id);
    t.fn(clock.now);
  }
  clock.now = end;
}
Date.now = () => clock.now;

// ---- the folder ---------------------------------------------------------------------

const files = new Map();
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
  renameSync(a, b) { files.set(b, files.get(a) ?? missing()); files.delete(a); },
  appendFileSync: (f, text) => { files.set(f, (files.get(f) || "") + text); },
};
const put = (name, data) => { files.set(`${HOME}/${name}`, typeof data === "string" ? data : JSON.stringify(data)); };
const read = (name) => JSON.parse(files.get(`${HOME}/${name}`) || "null");
const alive = new Set([77]);
const beat = () => put("upkeep/beats/program.json", { at: clock.now / 1000, pid: 77 });
const process = {
  argv: ["orb"], exit() { throw new Error("it left"); },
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
  whenReady: () => ({ then: (fn) => fn() }), quit: () => app.say("before-quit") };
const powerMonitor = { ...hears(), now: "active", getSystemIdleState: () => powerMonitor.now };
const ipcMain = hears();
let theWindow = null;
class BrowserWindow {
  constructor(how) {
    theWindow = this;
    Object.assign(this, hears(), { how, bounds: { x: how.x, y: how.y, width: how.width, height: how.height } });
    this.webContents = { ...hears(), forcefullyCrashRenderer: () => this.webContents.say("render-process-gone", {}, { reason: "killed" }),
      send: (what, now) => { told.push(now); page.say(what, {}, now); } };
  }
  getBounds() { return { ...this.bounds }; }
  setBounds(b) { this.bounds = b; }
  setIgnoreMouseEvents(through) { this.through = through; }
  loadURL() { this.webContents.say("did-finish-load"); return { catch() {} }; }
  setAlwaysOnTop() {}
  setVisibleOnAllWorkspaces() {}
  setContentProtection() {}
  showInactive() {}
}
const FRAME = "orb://app/orb.html";
const say = (what, ...rest) => ipcMain.say(what, { sender: theWindow.webContents, senderFrame: { url: FRAME } }, ...rest);
const electron = {
  app, BrowserWindow, powerMonitor, ipcMain,
  Menu: { setApplicationMenu() {}, buildFromTemplate: (items) => ({ popup: () => menus.push(items) }) },
  protocol: { registerSchemesAsPrivileged() {} },
  screen: { ...hears(), getPrimaryDisplay: () => ({ workArea: area }), getDisplayNearestPoint: () => ({ workArea: area }),
    getCursorScreenPoint: () => ({ ...pointer }) },
  session: { defaultSession: { ...hears(), protocol: { handle() {} }, webRequest: { onBeforeRequest() {} },
    setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, setDevicePermissionHandler() {} } },
  contextBridge: { exposeInMainWorld: (name, what) => { world[name] = what; } },
  ipcRenderer: { on: page.on, send: say },
};

// ---- the page -------------------------------------------------------------------------------

function element() {
  const e = { ...hears(), children: [], attributes: {}, dataset: {}, hidden: false, textContent: "", classes: new Set() };
  e.addEventListener = e.on;
  e.setAttribute = (k, v) => { e.attributes[k] = v; };
  e.replaceChildren = (...them) => { e.children = them; };
  e.setPointerCapture = (id) => { e.captured = id; };
  e.classList = { add: (c) => e.classes.add(c), remove: (c) => e.classes.delete(c),
    toggle: (c, on) => (on ? e.classes.add(c) : e.classes.delete(c)) };
  return e;
}
const parts = { face: element(), words: element(), jobs: element(), orb: element() };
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

// ---- running the real files ---------------------------------------------------------------------

const GIVEN = {
  setTimeout: later(false), setInterval: later(true), clearTimeout: drop, clearInterval: drop,
  requestAnimationFrame: (fn) => later(false)(fn, 16), cancelAnimationFrame: drop,
  matchMedia: () => ({ matches: false }), console: { warn: (t) => { print.push(t); } },
};

function run(source, given = {}, gives = "") {
  const all = { ...GIVEN, ...given };
  return new Function(...Object.keys(all), `${source}\n${gives}`)(...Object.values(all));
}

const paths = { join: (...p) => p.join("/") };
const state = () => {
  const module = { exports: {} };
  run(SOURCES["state.js"], { module, process, require: (what) => ({ fs, path: paths })[what] });
  return module.exports;
};
let holds = 0;
function start() {                            // main.js, its window, and the way between it and the page
  files.set("/orb/built.json", JSON.stringify({ name: "Juniper", home: HOME }));
  const crypto = { randomBytes: () => ({ toString: () => `hold${++holds}` }) };
  const built = { fs, path: paths, electron, "./state.js": state(), crypto };
  run(SOURCES["main.js"], { require: (what) => built[what], __dirname: "/orb", process });
  run(SOURCES["preload.js"], { require: (what) => built[what], window, document });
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
