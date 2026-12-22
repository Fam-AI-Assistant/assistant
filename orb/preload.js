// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The narrow way between the orb's page and its window (main.js). The page
// itself gets nothing: this watches the pointer for it, and says only that
// it's over the orb, that the orb is being moved, or that its menu was asked
// for. main.js looks at where the pointer really is, so nothing here can say.
"use strict";

const { ipcRenderer } = require("electron");

const MOVE_PX = 6;                            // less than this and a press is a press, not a move

let over = false;
let press = null;                             // {id, x, y, moving} while the button is down on the orb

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

function letGo() {
  if (press && press.moving) ipcRenderer.send("orb-move", "end");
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
    } else {
      press.moving ||= Math.hypot(e.screenX - press.x, e.screenY - press.y) >= MOVE_PX;
      if (press.moving) ipcRenderer.send("orb-move", "on");
    }
  }
});
hear(window, "pointerdown", (e) => {
  if (e.button !== 0 || !onTheOrb(e)) return;
  press = { id: e.pointerId, x: e.screenX, y: e.screenY, moving: false };
  document.documentElement.setPointerCapture(e.pointerId);
  ipcRenderer.send("orb-move", "hold");       // where it's held, in case this turns into a move
});
hear(window, "pointerup", letGo);
hear(window, "pointercancel", letGo);
hear(document, "pointerleave", () => { if (!press) setOver(false); });
hear(window, "contextmenu", (e) => {
  e.preventDefault();
  if (onTheOrb(e)) ipcRenderer.send("orb-menu");
});
