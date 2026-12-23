// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The steering inside God's Eye View. It isn't a part of that app or in its
// folder: gev_vite.config.mjs has the app's page load it, so it runs beside the
// app's own scripts and moves the globe with the app's own parts, looked at in
// the one version gev_globe.py says. It does nothing unless the page around the
// app is gev_globe_page.html, and it listens to nobody else.
//
// The page sends {type: 'assistant:steer', id, steps}. They're done in order:
// camera steps next to each other are one flight, and layers and styles go on
// while it flies. Marks wait for it, since the app turns to one that's out of
// view. What needs a layer or a mark to be there (follow, route, cockpit) waits
// for those. It's answered with {type: 'assistant:answer', id, answer}.
// globe_tool.py has looked at every step before it gets here, and says the answer
// in words.
//
//   fly      place | lat+lon, range_m, tilt (0 straight down .. 88 level), heading, seconds
//   camera   preset (overhead|angled|street|horizon|globe), range_m, zoom (2 is twice
//            as close), tilt, tilt_by, heading, turn_by, seconds
//   orbit, pan   direction, speed, once       stop
//   layers   on, off, only: names             layer_options   layer, options
//   style    style                            map   map
//   marks    marks, fly_to                    clear_marks
//   follow   query, layer                     stop_follow
//   route    label, speed: flies along a drawn way
//   cockpit  action, layer                    wait  seconds
import * as C from 'cesium';
import { getActiveCameraMotion, interruptCameraMotion } from '/src/cameraVerbs.js';
import { announceNavigationAuthority } from '/src/navigationPolicy.js';
import { voiceLayerAliasMap } from '/src/voice/layerManifest.js';

(() => {
  const PAGE = new URL(import.meta.url).searchParams.get('page');
  const CAMERA_STEPS = new Set(['fly', 'camera']);
  const QUICK_STEPS = new Set([
    'layers', 'layer_options', 'style', 'map', 'marks', 'clear_marks',
  ]);
  const FLIGHT_S = 1.5;

  if (window.parent === window) {
    // The whole app, in a tab of its own: the page around the globe can't tell that somebody's looking at this one.
    const seen = () => { if (!document.hidden) fetch('/assistant-seen', { method: 'POST' }).catch(() => {}); };
    setInterval(seen, 60000);
    document.addEventListener('visibilitychange', seen);
    seen();
    return;
  }
  if (new URLSearchParams(location.search).get('embed') !== '1') return;
  // Safari says who's around it. Where a browser doesn't, it's where this page was opened from.
  const around = location.ancestorOrigins ? location.ancestorOrigins[0] : document.referrer && new URL(document.referrer).origin;
  if (!PAGE || around !== PAGE) return;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const num = (v) => (v === null || v === undefined || v === '' ? null
    : Number.isFinite(Number(v)) ? Number(v) : null);

  let touched = 0;           // when a person last moved something here
  for (const kind of ['pointerdown', 'wheel', 'keydown', 'touchstart']) {
    window.addEventListener(kind, (e) => { if (e.isTrusted) touched = Date.now(); }, { capture: true, passive: true });
  }

  let gev = null;
  let followed = null;       // what it was told to follow, by the name it was found under
  let aliasMap = new Map();
  const geocodes = new Map();

  const booted = (async () => {
    const t0 = Date.now();
    while (Date.now() - t0 < 120000) {
      const g = window.__godsEyeView;
      if (g && g.viewer && g.dataManager && g.voiceCommands
          && typeof g.voiceCommands.runner === 'function') {
        gev = g;
        break;
      }
      await sleep(100);
    }
    if (!gev) throw new Error('the globe never finished starting');
    try { aliasMap = voiceLayerAliasMap(); } catch { /* ids and display names still match */ }
  })();

  const run = async (name, args = {}, how = {}) => {
    const out = await gev.voiceCommands.runner(name, args, how);
    return out && typeof out === 'object' ? out : { ok: out !== false };
  };

  // ---- places and ground ----------------------------------------------------

  function metersBetween(a, b) {
    const R = 6371008.8;
    const toR = Math.PI / 180;
    const dLat = (b.lat - a.lat) * toR;
    const dLon = (b.lng - a.lng) * toR;
    const s = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * toR)
      * Math.cos(b.lat * toR) * Math.sin(dLon / 2) ** 2;
    return 2 * R * Math.asin(Math.min(1, Math.sqrt(s)));
  }

  async function geocode(place) {
    const key = place.trim().toLowerCase();
    if (geocodes.has(key)) return geocodes.get(key);
    const r = await fetch(`/api/geocode?${new URLSearchParams({ q: place })}`);
    if (!r.ok) throw new Error(`couldn't look up "${place}" (${r.status})`);
    const top = (await r.json())?.results?.[0];
    const loc = top?.geometry?.location;
    if (!loc || !Number.isFinite(loc.lat)) throw new Error(`no place called "${place}"`);
    const box = top.geometry.viewport || top.geometry.bounds;
    const size = box ? metersBetween(box.southwest, box.northeast) : 0;
    const landmark = (top.types || []).some((t) =>
      ['point_of_interest', 'establishment', 'premise', 'tourist_attraction',
        'natural_feature', 'airport', 'park', 'stadium'].includes(t));
    const first = (top.address_components || [])[0];
    const found = {
      lat: loc.lat, lon: loc.lng, size_m: size, landmark,
      name: (first && first.long_name) || String(top.formatted_address || place).split(',')[0],
    };
    geocodes.set(key, found);
    return found;
  }

  async function groundAt(lat, lon) {
    const gf = gev.surfaceServices && gev.surfaceServices.groundFloor;
    if (!gf || typeof gf.cachedGroundFloor !== 'function') return 0;
    let h = gf.cachedGroundFloor(lat, lon);
    if (h == null && typeof gf.resolveGroundFloorCellsBounded === 'function') {
      await gf.resolveGroundFloorCellsBounded([{ lat, lon }]);
      h = gf.cachedGroundFloor(lat, lon);
    }
    return Number.isFinite(h) ? h : 0;
  }

  // ---- the camera, in terms of what it looks at --------------------------

  // The app stops drawing while its window can't be seen (the
  // screen asleep or locked, the window covered), so a depth pick reads an
  // old frame and a timed flight never moves: both are skipped then.
  const unseen = () => document.hidden;

  function centerPick() {
    const scene = gev.viewer.scene;
    const cam = gev.viewer.camera;
    const canvas = scene.canvas;
    const px = new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2);
    const camCarto = C.Cartographic.fromCartesian(cam.positionWC);
    let pos = null;
    try {
      if (scene.pickPositionSupported && !unseen()) pos = scene.pickPosition(px);
    } catch { pos = null; }
    // a depth pick far beyond where the view could be looking is noise
    if (pos && C.Cartesian3.distance(pos, cam.positionWC) > Math.max(5e4, camCarto.height * 20)) pos = null;
    if (!pos) {
      try {
        const ray = cam.getPickRay(px);
        pos = ray ? scene.globe.pick(ray, scene) : null;
      } catch { pos = null; }
    }
    if (!pos) pos = cam.pickEllipsoid(px, scene.globe.ellipsoid) || null;
    if (!pos) {
      // looking at the sky: aim at the ground ahead of the camera
      const ahead = Math.max(1000, camCarto.height * 2);
      const dir = C.Cartesian3.clone(cam.directionWC);
      pos = C.Cartesian3.add(cam.positionWC,
        C.Cartesian3.multiplyByScalar(dir, ahead, new C.Cartesian3()), new C.Cartesian3());
      const c = C.Cartographic.fromCartesian(pos);
      pos = C.Cartesian3.fromRadians(c.longitude, c.latitude, 0);
    }
    return pos;
  }

  function currentPose() {
    const cam = gev.viewer.camera;
    const target = centerPick();
    const t = C.Cartographic.fromCartesian(target);
    return {
      target,
      lat: C.Math.toDegrees(t.latitude),
      lon: C.Math.toDegrees(t.longitude),
      ground: t.height,
      range: C.Cartesian3.distance(cam.positionWC, target),
      heading: (C.Math.toDegrees(cam.heading) + 360) % 360,
      tilt: clamp(90 + C.Math.toDegrees(cam.pitch), 0, 90),
    };
  }

  let cockpitTurn = 0;       // one that's still getting ready is called off when the view is sent elsewhere
  const inCockpit = () => !!(gev.styleManager && gev.styleManager.cockpitView && gev.styleManager.cockpitView.active);

  async function releaseCamera() {
    // the cockpit puts its own view back on every frame, so it's left first
    cockpitTurn += 1;
    if (inCockpit()) await run('control_cockpit', { action: 'exit' }).catch(() => null);
    try { interruptCameraMotion('the-assistant'); } catch { /* fine */ }
    try { announceNavigationAuthority('the-assistant'); } catch { /* fine */ }
    if (gev.viewer.trackedEntity) {
      return run('stop_tracking', {}).catch(() => null);
    }
    return null;
  }

  function flyPose(pose, seconds) {
    const cam = gev.viewer.camera;
    const target = pose.target || C.Cartesian3.fromDegrees(pose.lon, pose.lat, pose.ground || 0);
    const pitch = C.Math.toRadians(clamp(pose.tilt, 0, 88) - 90);
    const offset = new C.HeadingPitchRange(
      C.Math.toRadians(((pose.heading % 360) + 360) % 360), pitch,
      clamp(pose.range, 30, 2.5e7));
    const jump = () => {
      cam.lookAt(target, offset);
      cam.lookAtTransform(C.Matrix4.IDENTITY);
      gev.requestRender && gev.requestRender('the-assistant');
    };
    if (seconds <= 0 || unseen()) {
      jump();
      return Promise.resolve(true);
    }
    return new Promise((resolve) => {
      let settled = false;
      const done = (ok) => { if (!settled) { settled = true; resolve(ok); } };
      cam.flyToBoundingSphere(new C.BoundingSphere(target, 0.0), {
        offset, duration: seconds,
        complete: () => done(true), cancel: () => done(false),
      });
      gev.requestRender && gev.requestRender('the-assistant');
      // drawing stopped mid-flight (the screen went to sleep): land there now
      setTimeout(() => {
        if (settled) return;
        try { cam.cancelFlight(); } catch { /* fine */ }
        jump();
        done(true);
      }, (seconds + 2.5) * 1000);
    });
  }

  const PRESETS = {
    overhead: { tilt: 0 },
    angled: { tilt: 55 },
    street: { tilt: 82, range_m: 140 },
    horizon: { tilt: 86 },
  };

  // Fold one camera step into the pose the flight will end on.
  async function foldCamera(pose, step, notes) {
    if (step.do === 'fly') {
      let place = null;
      if (step.place) {
        place = await geocode(String(step.place));
        notes.push(`found ${place.name}`);
      } else if (num(step.lat) !== null && num(step.lon) !== null) {
        place = { lat: num(step.lat), lon: num(step.lon), size_m: 0, landmark: false };
      } else {
        throw new Error('fly needs a place or lat and lon');
      }
      const range = num(step.range_m) ?? clamp(
        place.size_m * 1.3, place.landmark ? 900 : 1500, 1.2e7);
      const tilt = num(step.tilt) ?? (range < 20000 ? 55 : range < 400000 ? 35 : 0);
      const near = range < 60000;
      // a landmark up close: aim partway up it, so a tower isn't cut off
      const lift = place.landmark && range < 3000 && tilt > 30 ? range * 0.18 : 0;
      pose = {
        lat: place.lat, lon: place.lon, target: null,
        ground: (near ? await groundAt(place.lat, place.lon) : 0) + lift,
        range, tilt, heading: num(step.heading) ?? 0, place: place.name || step.place,
      };
      return pose;
    }
    // step.do === 'camera': relative to where the camera looks now
    if (step.preset === 'globe') {
      pose = { ...pose, range: 1.6e7, tilt: 0, heading: 0 };
      return pose;
    }
    const preset = PRESETS[step.preset] || {};
    const next = { ...pose };
    if (step.preset === 'street') {
      // down at the ground under what it looks at, not on a rooftop
      next.target = null;
      next.ground = await groundAt(next.lat, next.lon);
    }
    if (preset.tilt !== undefined) next.tilt = preset.tilt;
    if (preset.range_m !== undefined) next.range = preset.range_m;
    const zoom = step.zoom;
    if (zoom !== undefined && zoom !== null) {
      const words = { in: 2, closer: 2, out: 0.5, farther: 0.5, 'a little in': 1.4,
        'a little out': 0.7, 'way in': 5, 'way out': 0.2 };
      const f = typeof zoom === 'string' && words[zoom.toLowerCase()] !== undefined
        ? words[zoom.toLowerCase()] : num(zoom);
      if (!f || f <= 0) throw new Error(`zoom "${zoom}" isn't a direction or factor`);
      next.range = next.range / f;
    }
    if (num(step.range_m) !== null) next.range = num(step.range_m);
    if (num(step.tilt) !== null) next.tilt = num(step.tilt);
    if (num(step.tilt_by) !== null) next.tilt += num(step.tilt_by);
    if (num(step.heading) !== null) next.heading = num(step.heading);
    if (num(step.turn_by) !== null) next.heading += num(step.turn_by);
    next.tilt = clamp(next.tilt, 0, 88);
    next.heading = ((next.heading % 360) + 360) % 360;
    // keep the camera above the ground it looks at
    const minRange = next.tilt > 70 ? 60 : 30;
    next.range = clamp(next.range, minRange, 2.5e7);
    return next;
  }

  // ---- layers ----------------------------------------------------------------------

  function layerId(name) {
    if (!name) return null;
    const raw = String(name).trim().toLowerCase();
    const all = gev.dataManager.getAll();
    if (all.some((l) => l.id === raw)) return raw;
    for (const key of [raw, raw.replace(/-/g, ' '), raw.replace(/ layer$/, ''),
      raw.replace(/s$/, '')]) {
      if (aliasMap.has(key)) return aliasMap.get(key);
    }
    const byName = all.find((l) => String(l.name || '').toLowerCase() === raw);
    if (byName) return byName.id;
    const partial = all.filter((l) => String(l.name || '').toLowerCase().includes(raw));
    return partial.length === 1 ? partial[0].id : null;
  }

  async function setLayer(id, enabled) {
    const out = await Promise.race([
      run('set_layer_visibility', { layerId: id, enabled }),
      sleep(8000).then(() => ({ ok: true, slow: true })),
    ]);
    const layer = gev.dataManager.getAll().find((l) => l.id === id) || {};
    return {
      layer: id, name: layer.name || id, enabled: !!layer.enabled,
      ok: out.ok !== false && !!layer.enabled === enabled,
      count: layer.stats ? layer.stats.count || 0 : 0,
      ...(out.slow ? { note: 'still loading' } : {}),
      ...(out.error ? { error: String(out.error) } : {}),
    };
  }

  async function layersStep(step) {
    const unknown = [];
    const want = (list) => (Array.isArray(list) ? list : list ? [list] : [])
      .map((n) => { const id = layerId(n); if (!id) unknown.push(n); return id; })
      .filter(Boolean);
    const on = want(step.on);
    const off = want(step.off);
    if (step.only !== undefined) {
      const only = want(step.only);
      // one of them under a wrong name would switch off what they have on
      if (unknown.length) return { ok: false, changes: [], unknown };
      on.push(...only);
      for (const l of gev.dataManager.getAll()) {
        if (l.enabled && !only.includes(l.id)) off.push(l.id);
      }
    }
    const changes = await Promise.all([
      ...off.filter((id) => !on.includes(id)).map((id) => setLayer(id, false)),
      ...on.map((id) => setLayer(id, true)),
    ]);
    return {
      ok: !unknown.length && changes.every((c) => c.ok),
      changes,
      ...(unknown.length ? { unknown } : {}),
    };
  }

  function layerOptionsStep(step) {
    const id = layerId(step.layer);
    if (!id) return { ok: false, error: `no layer called "${step.layer}"` };
    const opts = step.options && typeof step.options === 'object' ? step.options : {};
    const accepted = gev.dataManager.setLayerParams(id, opts, { origin: 'tool' });
    const now = gev.dataManager.getLayerParams(id) || {};
    const stuck = Object.entries(opts).filter(([k, v]) => now[k] !== v).map(([k]) => k);
    return {
      ok: accepted !== false && !stuck.length, layer: id,
      options: Object.fromEntries(Object.keys(opts).map((k) => [k, now[k]])),
      ...(stuck.length ? { didnt_take: stuck } : {}),
    };
  }

  // ---- one step at a time ---------------------------------------------------------

  // A route is told to the app as the places it goes by, everything else as it is.
  function mark(m) {
    if (m.type !== 'route') return m;
    const { target, latitude, longitude, toTarget, toLatitude, toLongitude, ...more } = m;
    return { ...more, points: [{ target, latitude, longitude },
      { target: toTarget, latitude: toLatitude, longitude: toLongitude }] };
  }

  // The app turns down a name that's far from what's on the screen, unless it may fly
  // there. So what it turned down is asked for once more, and it may.
  async function marksStep(step) {
    const put = (list, flyTo) => run('annotate_map', { annotations: list, flyTo, persist: true });
    const list = (Array.isArray(step.marks) ? step.marks : []).map(mark);
    const first = await put(list, !!step.fly_to);
    const rows = Array.isArray(first.items) && first.items.length === list.length ? first.items : [];
    const missed = list.filter((_, n) => rows[n] && !rows[n].ok);
    if (step.fly_to || !missed.length) return { ...first, flew: !!step.fly_to && first.ok };
    const again = await put(missed, true);
    return { ...again, ok: first.ok || again.ok, flew: again.ok, partial: again.failed > 0,
      routeFallback: first.routeFallback || again.routeFallback };
  }

  async function quickStep(step) {
    switch (step.do) {
      case 'layers': return layersStep(step);
      case 'layer_options': return layerOptionsStep(step);
      case 'style': return run('set_visual_style', { style: String(step.style || '') });
      case 'map': return run('set_map_stack', { stack: String(step.map || '') });
      case 'marks': return marksStep(step);
      case 'clear_marks': return run('clear_annotations', {});
      default: return { ok: false, error: `unknown step "${step.do}"` };
    }
  }

  async function motionStep(step) {
    switch (step.do) {
      case 'orbit': return run('move_camera', {
        motion: 'orbit', direction: step.direction === 'left' ? 'left' : 'right',
        speed: ['slow', 'normal', 'fast'].includes(step.speed) ? step.speed : 'slow',
        mode: step.once ? 'once' : 'continuous',
      });
      case 'pan': return run('move_camera', {
        motion: 'pan', direction: step.direction || 'right',
        speed: ['slow', 'normal', 'fast'].includes(step.speed) ? step.speed : 'normal',
        mode: step.once === false ? 'continuous' : 'once',
      });
      case 'stop': return run('move_camera', { motion: 'stop' });
      case 'follow': {
        const out = await run('track_entity', {
          query: String(step.query || ''), ...(step.layer ? { layerId: layerId(step.layer) || step.layer } : {}),
        });
        followed = out.ok ? { label: String(out.label || step.query) } : null;
        return out;
      }
      case 'stop_follow': return run('stop_tracking', {});
      case 'cockpit': {
        const mine = cockpitTurn += 1;
        const out = run('control_cockpit', {
          action: step.action || 'enter', ...(step.layer ? { targetLayer: layerId(step.layer) || step.layer } : {}),
        }, { isCurrent: () => mine === cockpitTurn });
        out.catch(() => {});
        // the first time it can take a minute, while it gets its own layers
        return Promise.race([out, sleep(10000).then(() => ({ ok: true, slow: true }))]);
      }
      case 'route': return run('fly_route', {
        ...(step.label ? { label: String(step.label) } : {}), ...(step.speed ? { speed: String(step.speed) } : {}),
      });
      case 'wait': await sleep(clamp(num(step.seconds) ?? 1, 0, 10) * 1000); return { ok: true };
      default: return { ok: false, error: `unknown step "${step.do}"` };
    }
  }

  function brief(out) {
    if (!out || typeof out !== 'object') return { ok: out !== false };
    const keep = {};
    for (const k of ['ok', 'error', 'action', 'changes', 'unknown', 'layer', 'options',
      'didnt_take', 'failedLabels', 'routeFallback', 'flew', 'slow', 'style', 'stack', 'motion', 'direction', 'speed', 'mode', 'label',
      'tracked', 'name', 'count', 'say', 'message']) {
      if (out[k] !== undefined) keep[k] = out[k];
    }
    if (keep.ok === undefined) keep.ok = out.ok !== false;
    if (out.partial) keep.ok = false;   // some of the marks aren't there
    return keep;
  }

  async function steer(steps) {
    const results = [];
    const pending = [];
    let flight = null;       // the camera flight in progress, if any
    let i = 0;
    while (i < steps.length) {
      const step = steps[i] || {};
      if (CAMERA_STEPS.has(step.do)) {
        // every camera step in a row becomes one flight
        const group = [];
        while (i < steps.length && CAMERA_STEPS.has((steps[i] || {}).do)) group.push(steps[i++]);
        if (flight) await flight;
        await releaseCamera();
        const notes = [];
        let pose;
        try {
          pose = currentPose();
          for (const s of group) pose = await foldCamera(pose, s, notes);
        } catch (e) {
          results.push({ do: group.map((s) => s.do).join('+'), ok: false,
            error: String(e.message || e) });
          continue;
        }
        const seconds = clamp(num(group[group.length - 1].seconds) ?? FLIGHT_S, 0, 8);
        const began = Date.now();
        const entry = { do: group.map((s) => s.do).join('+'), ok: true, notes };
        results.push(entry);
        flight = flyPose(pose, seconds).then(async (done) => {
          // just after it opens, the app puts its own last view back over the first flight
          if (!done && touched < began) done = await flyPose(pose, seconds);
          entry.ok = done;
          if (!done) entry.error = touched < began ? 'the flight was interrupted' : 'someone moved the globe during the flight';
        });
        continue;
      }
      i += 1;
      if (QUICK_STEPS.has(step.do)) {
        // layers, style and map don't wait for the camera
        if (step.do === 'marks' && flight) { await flight; flight = null; }
        if (step.do === 'clear_marks') await Promise.all(pending);
        const entry = { do: step.do };
        results.push(entry);
        pending.push(quickStep(step).then(
          (out) => Object.assign(entry, brief(out)),
          (e) => Object.assign(entry, { ok: false, error: String(e.message || e) }),
        ));
        continue;
      }
      if (flight) { await flight; flight = null; }
      await Promise.all(pending);
      let out;
      try { out = brief(await motionStep(step)); } catch (e) { out = { ok: false, error: String(e.message || e) }; }
      results.push({ do: step.do, ...out });
    }
    if (flight) await flight;
    await Promise.all(pending);
    return results;
  }

  function readState() {
    const st = { };
    try {
      const p = currentPose();
      const camCarto = C.Cartographic.fromCartesian(gev.viewer.camera.positionWC);
      Object.assign(st, {
        looking_at: { lat: +p.lat.toFixed(5), lon: +p.lon.toFixed(5) },
        range_m: Math.round(p.range), tilt: Math.round(p.tilt),
        heading: Math.round(p.heading), camera_height_m: Math.round(camCarto.height),
      });
    } catch (e) { st.camera_error = String(e.message || e); }
    try {
      st.layers = gev.dataManager.getAll().filter((l) => l.enabled).map((l) => ({
        id: l.id, name: l.name, count: l.stats ? l.stats.count || 0 : 0,
        ...(l.stats && l.stats.error ? { error: String(l.stats.error) } : {}),
      }));
    } catch { st.layers = []; }
    try { st.style = gev.styleManager.activeStyle || 'normal'; } catch { /* fine */ }
    try { st.map = gev.mapStackController && gev.mapStackController.getActiveId(); } catch { /* fine */ }
    try {
      const m = getActiveCameraMotion();
      st.motion = m ? `${m.kind}${m.speed ? ` (${m.speed})` : ''}` : 'still';
    } catch { /* fine */ }
    try {
      const t = gev.viewer.trackedEntity;
      if (t && followed) followed.id ??= t.id;
      if (t) st.following = String((followed && followed.id === t.id && followed.label) || t.name || 'something');
      else followed = null;
    } catch { /* fine */ }
    try { st.marks = gev.annotations.list().length; } catch { /* fine */ }
    if (unseen()) st.unseen = true;
    return st;
  }

  const say = (what) => window.parent.postMessage(what, PAGE);
  let queue = Promise.resolve();
  window.addEventListener('message', (event) => {
    if (event.source !== window.parent || event.origin !== PAGE) return;
    const { type, id, steps } = event.data || {};
    if (type === 'assistant:hello') {
      booted.then(() => say({ type: 'assistant:ready' }), () => {});
      return;
    }
    if (type !== 'assistant:steer') return;
    queue = queue.then(async () => {
      let answer;
      try {
        await booted;
        const results = await steer(Array.isArray(steps) ? steps : []);
        answer = { ok: results.every((r) => r.ok !== false), results, state: readState() };
      } catch (e) {
        answer = { ok: false, error: String(e.message || e) };
      }
      say({ type: 'assistant:answer', id, answer });
    });
  });
})();
