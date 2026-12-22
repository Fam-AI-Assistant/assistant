// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// What the assistant is doing, read from the small files it leaves for a
// screen (assistant/signals.py), as the few things the orb's page shows.
// Any of them may be missing, half true or nonsense: then there's simply less
// to show.
"use strict";

const fs = require("fs");
const path = require("path");

const BIGGEST = 64 * 1024;                    // none of these is ever near this
const MOODS = { idle: "", listening: "Listening", thinking: "Thinking", speaking: "Speaking" };
const DOING = { running: "", waiting: "waiting", paused: "paused" };      // the jobs worth a line, and what it adds
const MOST_JOBS = 3;
const MOST_NAME = 40;
const WAVE_FRESH_S = 0.4;                     // it's written fifteen times a second while there's sound
const WAVE_POINTS = 64;
const HEARD_BY_S = 1.5;                       // held this long, it's listening or it isn't going to
const BEAT_STALE_S = 150;                     // heartbeat.py's own limit for the program's beat

function text(file) {
  try {
    return fs.statSync(file).size > BIGGEST ? "" : fs.readFileSync(file, "utf8");
  } catch {
    return "";
  }
}

function json(file) {
  try {
    const got = JSON.parse(text(file));
    return got && typeof got === "object" ? got : {};
  } catch {
    return {};
  }
}

function alive(pid) {
  if (!Number.isInteger(pid) || pid <= 1) return false;
  try {
    process.kill(pid, 0);                     // 0 asks whether it's there; it sends nothing
    return true;
  } catch (e) {
    return e.code === "EPERM";
  }
}

// Whether the assistant's program is up. The beat is every half minute, so its
// number says sooner when it has gone.
function running(home, now) {
  const beat = json(path.join(home, "upkeep", "beats", "program.json"));
  return Number.isFinite(beat.at) && now - beat.at <= BEAT_STALE_S && alive(beat.pid);
}

function wave(state, now) {
  const { ts, samples } = json(path.join(state, "waveform.json"));
  if (!Number.isFinite(ts) || Math.abs(now - ts) > WAVE_FRESH_S || !Array.isArray(samples) || samples.length !== WAVE_POINTS) return null;
  return samples.map((s) => (Number.isFinite(s) ? Math.max(-1, Math.min(1, s / 32768)) : 0));
}

function jobs(state) {
  const { items } = json(path.join(state, "jobs.json"));
  const open = (Array.isArray(items) ? items : [])
    .filter((j) => j && typeof j.description === "string" && typeof j.status === "string"
      && Object.hasOwn(DOING, j.status));
  open.sort((a, b) => (b.status === "running") - (a.status === "running"));
  const lines = open.slice(0, MOST_JOBS).map((j) => ({
    name: j.description.slice(0, MOST_NAME), doing: DOING[j.status], running: j.status === "running" }));
  const more = open.length - lines.length;
  if (more > 0) lines[lines.length - 1] = { name: `and ${more + 1} more`, doing: "", running: false };
  return lines;
}

// Which of the orb's buttons would do anything, and whether it's muted.
const NOTHING = { stop: false, replay: false, mute: false, muted: false };
function controls(state) {
  const { voice, muted, stop, replay, asking } = json(path.join(state, "controls.json"));
  const can = { stop: stop === true, replay: replay === true, mute: voice === true, muted: muted === true };
  return { can, asking: asking === true };
}

// `held`: how many seconds somebody has been holding the orb to talk, or null.
// `alert`: whether there's an alert beside the orb that nobody has closed.
function look(home, name, held, now = Date.now() / 1000, alert = false) {
  if (!running(home, now)) return { mood: "off", words: `${name} isn't running`, wave: null, jobs: [], can: NOTHING };
  const state = path.join(home, "state");
  const said = text(path.join(state, "voice_state")).trim();
  const mood = Object.hasOwn(MOODS, said) ? said : "idle";
  const { can, asking } = controls(state);
  let words = MOODS[mood];
  if (can.muted && asking) words = "Waiting for your yes or no";      // it was asked, and nobody could hear it
  else if (can.muted && mood === "idle") words = "Muted";
  if (held !== null && mood !== "listening") {
    if (!fs.existsSync(path.join(state, "talk_ready"))) words = "Holding to talk isn't on";
    else if (held > HEARD_BY_S && mood === "idle") words = "It isn't listening";
  }
  return { mood: alert && mood === "idle" ? "alert" : mood, words, wave: mood === "speaking" ? wave(state, now) : null,
    jobs: jobs(state), can };
}

module.exports = { look, json, NOTHING };
