// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The orb's icon in the menu bar: a small orb, with how many jobs are being
// worked on and how many messages nobody has read beside it, when there are
// any. A click opens the orb's own menu (main.js), so it can be reached when
// the orb is behind something or on another screen. It shows numbers only: a
// menu bar is seen by whoever walks past, and shows in a shared screen.
"use strict";

const { Tray, nativeImage } = require("electron");

const GEAR = "\u2699\uFE0E";                  // \uFE0E: as a plain sign in the menu bar's own color, never an emoji
const LETTER = "\u2709\uFE0E";
const MOST = 99;

const some = (n, one, more = `${one}s`) => `${n} ${n === 1 ? one : more}`;
const short = (n) => (n > MOST ? `${MOST}+` : String(n));

// What stands beside the icon. `counts` is state.js's, null while the
// assistant isn't running.
function beside(counts) {
  if (!counts) return "";
  return [[GEAR, counts.working], [LETTER, counts.unread]].filter(([, n]) => n > 0).map(([sign, n]) => ` ${sign}${short(n)}`).join("");
}

// The same in words, and what else there is to know: the first lines of the menu.
function inWords(counts, name, plan) {
  if (!counts) return [`${name} isn't running`];
  const { working, waiting, paused, unread } = counts;
  return [
    working ? `Working on ${some(working, "job")}` : "Nothing being worked on",
    ...(waiting ? [`${some(waiting, "job")} waiting`] : []),
    ...(paused ? [`${some(paused, "job")} paused`] : []),
    ...(unread ? [some(unread, "unread message")] : []),
    ...(plan && !plan.old ? [`Claude plan: ${plan.meters.map((m) => `${m.name.toLowerCase()} ${m.used}%`).join(", ")}`] : []),
  ];
}

// Puts it up. `menu` makes the menu as it is right then, so what it offers is
// never old. Throws if the icon can't be read.
function putUp(icon, menu) {
  const image = nativeImage.createFromPath(icon);          // and the one twice the size beside it, for a sharp screen
  if (image.isEmpty()) throw new Error("no icon");
  image.setTemplateImage(true);               // macOS colors it to fit the menu bar
  const tray = new Tray(image);
  const open = () => tray.popUpContextMenu(menu());
  tray.on("click", open);
  tray.on("right-click", open);
  let was = "";
  return {
    tell(counts, name) {
      const now = [beside(counts), [name, ...inWords(counts, name)].join("\n")];
      if (JSON.stringify(now) === was) return;
      was = JSON.stringify(now);
      tray.setTitle(now[0], { fontType: "monospacedDigit" });
      tray.setToolTip(now[1]);
    },
  };
}

module.exports = { putUp, beside, inWords };
