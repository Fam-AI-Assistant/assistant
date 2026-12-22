// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The narrow way between a page and its window (main.js). A page itself is
// only told what to show, and can say nothing. This watches the pointer for it.
//
// The orb's page: it says only that the pointer is over the orb or a button,
// that the orb is being moved or held to talk, that one of its buttons was
// clicked, or that its menu was asked for. A press that moves is a move; one
// that stays put is a hold to talk.
//
// The alerts' page (alert.html): it says which alerts are drawn, how high they
// are together, and which were closed.
//
// The install's page (installer.html): it says how high the card is, and which
// of its buttons was clicked.
//
// Setup's page (setup.html): it says which button was clicked and what was
// typed or picked, on which screen, and that the screen is drawn.
//
// main.js looks at where the pointer really is, so nothing here can say. In
// setup's window, which a keyboard works too, it looks at whether that's the
// window being used.
"use strict";

const { contextBridge, ipcRenderer } = require("electron");

const MOVE_PX = 6;                            // less than this and a press is a press, not a move
const HOLD_MS = 200;                          // held still this long, it's to talk
const RENEW_MS = 400;                         // while it's held; click_talk.py gives up after 1.5 seconds without
const IN_SIGHT_PX = 380;                      // a card further down than this has to be scrolled to (main.js, CARDS_HEIGHT)
const NEAR_MS = 4000;                         // how long the buttons stay after the pointer was last seen moving
const FRESH_MS = 400;                         // a click this soon after a new question was meant for the last one

let over = false;
let near = 0;                                 // the timer that hides the buttons again
let press = null;                             // {id, x, y, moving, talking, timer} while the button is down on the orb

function onTheOrb(e) {
  const orb = document.getElementById("orb");
  if (!orb) return false;
  const r = orb.getBoundingClientRect();      // it's round: a corner of its box is empty screen
  return Math.hypot(e.clientX - (r.left + r.width / 2), e.clientY - (r.top + r.height / 2)) <= r.width / 2;
}

function button(e, what) {
  return e.target && e.target.closest ? e.target.closest(`[data-${what}]`) : null;
}

// The buttons show while the pointer is about, and stay as long as it rests on
// them. Clicks elsewhere in the window still go to whatever is behind it.
function setNear(now, onThem = false) {
  clearTimeout(near);
  document.documentElement.classList.toggle("near", now);
  if (now && !onThem) near = setTimeout(() => setNear(false), NEAR_MS);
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

function theOrb() {
  hear(window, "pointermove", (e) => {
    if (!press) {
      const onThem = Boolean(e.target && e.target.closest && e.target.closest("#buttons"));
      setNear(true, onThem);
      setOver(onTheOrb(e) || onThem);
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
  hear(document, "pointerleave", () => { if (!press) { setNear(false); setOver(false); } });
  hear(window, "click", (e) => {
    const b = button(e, "ask");
    if (b && !b.disabled) ipcRenderer.send("orb-ask", b.dataset.ask);
  });
  hear(window, "contextmenu", (e) => {
    e.preventDefault();
    letGo();                                    // the menu takes the pointer, so the letting go is never seen
    if (onTheOrb(e)) ipcRenderer.send("orb-menu");
  });

  contextBridge.exposeInMainWorld("assistant", {
    hear: (show) => { ipcRenderer.on("orb-state", (_e, now) => show(now)); },
  });
}

// ---- the alerts' page ------------------------------------------------------------------

// Read off the page itself once it has been drawn, so an alert the page didn't
// show is never said to be on the screen.
function drawn() {
  const there = [...document.querySelectorAll("[data-alert]")].filter((c) => c.getBoundingClientRect().top < IN_SIGHT_PX);
  const high = Math.ceil(document.getElementById("cards").getBoundingClientRect().height);
  ipcRenderer.send("alert-drawn", there.map((c) => [c.dataset.alert, c.dataset.go]), high);
}

function theAlerts() {
  hear(window, "click", (e) => {
    const b = button(e, "close");
    if (b) ipcRenderer.send("alert-close", b.dataset.close.split(" "));
  });
  contextBridge.exposeInMainWorld("assistant", {
    hear: (show) => {
      ipcRenderer.on("alerts", (_e, now) => {
        show(now);
        requestAnimationFrame(() => requestAnimationFrame(drawn));      // the second comes once the first is drawn
      });
    },
  });
}

// ---- the install's page ------------------------------------------------------------------

function high() {
  ipcRenderer.send("installer-high", Math.ceil(document.getElementById("cards").getBoundingClientRect().height));
}

function theInstall() {
  hear(window, "click", (e) => {
    const b = button(e, "do");
    if (b && !b.disabled) ipcRenderer.send("installer-do", b.dataset.do);
  });
  contextBridge.exposeInMainWorld("assistant", {
    hear: (show) => {
      ipcRenderer.on("installer", (_e, now) => {
        show(now);
        high();
      });
    },
  });
}

// ---- setup's page ---------------------------------------------------------------------------

function theSetup() {
  let n = null;                               // the screen that's up
  let waiting = false;                        // for the next one: one click is one answer
  let fresh = 0;                              // the timer until the one that's up has been there long enough to read
  const wait = (now) => {
    waiting = now;
    document.documentElement.classList.toggle("waiting", now);
  };
  const send = (b) => {
    if (n === null || waiting || fresh || b.disabled) return;
    const field = document.getElementById("field");
    const picked = document.querySelector("input[name=pick]:checked");
    wait(true);
    ipcRenderer.send("setup-do", n, b.dataset.do, b.dataset.words || (field || picked || { value: "" }).value);
  };
  hear(window, "click", (e) => {
    const b = button(e, "do");
    if (b && !(e.detail > 1)) send(b);        // the second half of a double click was meant for the screen before
  });
  hear(window, "keydown", (e) => {            // Return in the field or on a pick is Go on
    const go = document.getElementById("go");
    if (e.key === "Enter" && !e.repeat && !e.isComposing && go && e.target && e.target.tagName === "INPUT") send(go);
  });
  const seen = (which) => { if (n === which) ipcRenderer.send("setup-drawn", which); };
  contextBridge.exposeInMainWorld("assistant", {
    hear: (show) => {
      ipcRenderer.on("setup", (_e, now) => {
        show(now);
        n = now.n;
        wait(false);
        clearTimeout(fresh);
        fresh = setTimeout(() => { fresh = 0; }, FRESH_MS);
        requestAnimationFrame(() => requestAnimationFrame(() => seen(now.n)));
      });
    },
  });
}

if (location.pathname === "/alert.html") theAlerts();
else if (location.pathname === "/setup.html") theSetup();
else if (location.pathname === "/installer.html") theInstall();
else theOrb();
