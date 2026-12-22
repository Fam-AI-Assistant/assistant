// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The narrow way between the orb's page and its window (main.js). The page
// itself is only told what to show, and can say nothing. This watches the
// pointer for it, and says only that it's over the orb, that the orb is being
// moved or held to talk, or that its menu was asked for. main.js looks at where
// the pointer really is, so nothing here can say.
//
// A press that moves is a move; one that stays put is a hold to talk.
"use strict";

const { contextBridge, ipcRenderer } = require("electron");

const MOVE_PX = 6;                            // less than this and a press is a press, not a move
const HOLD_MS = 200;                          // held still this long, it's to talk
const RENEW_MS = 400;                         // while it's held; click_talk.py gives up after 1.5 seconds without

let over = false;
let press = null;                             // {id, x, y, moving, talking, timer} while the button is down on the orb

function onTheOrb(e) {
  const orb = document.getElementById("orb");
  if (!orb) return false;
  const r = orb.getBoundingClientRect();      // it's round: a corner of its box is empty screen
  return Math.hypot(e.clientX - (r.left + r.width / 2), e.clientY - (r.top + r.height / 2)) <= r.width / 2;
}

function setOver(now) {
  if (now === over) return;
  over = now;
  ipcRenderer.send("orb-over", over);         // off the orb, clicks go to whatever is behind it
}

function talk() {
  press.talking = true;
  ipcRenderer.send("orb-talk", "hold");
  press.timer = setInterval(() => ipcRenderer.send("orb-talk", "on"), RENEW_MS);
}

function letGo() {
  if (!press) return;
  clearInterval(press.timer);                 // either kind of timer
  if (press.moving) ipcRenderer.send("orb-move", "end");
  if (press.talking) ipcRenderer.send("orb-talk", "end");
  press = null;
}

// The page can make up events of its own; only the ones from a real pointer count.
function hear(where, what, then) {
  where.addEventListener(what, (e) => { if (e.isTrusted) then(e); });
}

hear(window, "pointermove", (e) => {
  if (!press) {
    setOver(onTheOrb(e));
  } else if (e.pointerId === press.id) {
    if (!(e.buttons & 1)) {                   // let go somewhere it couldn't be seen
      letGo();
    } else if (!press.talking) {
      if (!press.moving && Math.hypot(e.screenX - press.x, e.screenY - press.y) >= MOVE_PX) {
        press.moving = true;
        clearTimeout(press.timer);
      }
      if (press.moving) ipcRenderer.send("orb-move", "on");
    }
  }
});
hear(window, "pointerdown", (e) => {
  if (e.button !== 0 || e.ctrlKey || !onTheOrb(e)) return;      // Control and a click asks for the menu
  letGo();
  press = { id: e.pointerId, x: e.screenX, y: e.screenY, moving: false, talking: false, timer: setTimeout(talk, HOLD_MS) };
  document.documentElement.setPointerCapture(e.pointerId);
  ipcRenderer.send("orb-move", "hold");       // where it's held, in case this turns into a move
});
hear(window, "pointerup", letGo);
hear(window, "pointercancel", letGo);
hear(document, "pointerleave", () => { if (!press) setOver(false); });
hear(window, "contextmenu", (e) => {
  e.preventDefault();
  letGo();                                    // the menu takes the pointer, so the letting go is never seen
  if (onTheOrb(e)) ipcRenderer.send("orb-menu");
});

contextBridge.exposeInMainWorld("assistant", {
  hear: (show) => { ipcRenderer.on("orb-state", (_e, now) => show(now)); },
});
