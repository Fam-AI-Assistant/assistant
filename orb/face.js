// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The orb's face: a glass ball with a net of light in it, a bright star at its
// heart, and rings going round it. Its color says what it's doing, and while
// it speaks the star, the net and the outside ring move with the voice. The
// drawing is our own, on the noise in noise.js. The owner can turn its color
// and change its speed (looks.py), but thinking is amber and an alert is red
// whatever they pick.
//
// Sizes are in halves of the picture: 1 is from the middle to the edge.
"use strict";

const GLASS = 0.56;                           // a little under the size of #orb (orb.css), where the pointer takes hold
const NET = 0.485;
const AGAIN = 1734;                           // the noise is back where it began by then, everywhere it's used below

// How it looks doing each thing. `spin` is how fast it turns, `stir` how much
// the net moves by itself, `dots` how full the outside rings' dots are (1 is
// a whole line). Every number glides from one look to the next.
const LOOKS = {
  idle: { color: [0.16, 0.52, 1.0], spin: 0.10, stir: 0.03, core: 0.80, rings: 0.95, dots: 0.22 },
  listening: { color: [0.16, 0.60, 1.0], spin: 0.35, stir: 0.08, core: 1.0, rings: 1.25, dots: 0.45 },
  thinking: { color: [1.0, 0.60, 0.14], spin: 0.90, stir: 0.05, core: 0.90, rings: 1.6, dots: 0.86 },
  speaking: { color: [0.16, 0.53, 1.0], spin: 0.30, stir: 0.04, core: 1.05, rings: 1.25, dots: 0.60 },
  alert: { color: [1.0, 0.17, 0.20], spin: 0.55, stir: 0.06, core: 1.1, rings: 1.3, dots: 0.30 },
  off: { color: [0.42, 0.47, 0.54], spin: 0.0, stir: 0.0, core: 0.12, rings: 0.4, dots: 0.22 },
};

const PLAIN = ["idle", "listening", "speaking"];      // the ones that take the color that was picked
const BLUE = 214;                             // where idle's own color is on the wheel: the usual one (state.js, USUAL)

// A color turned round the wheel, as bright and as strong as it was.
function hued([r, g, b], by) {
  const top = Math.max(r, g, b);
  const least = Math.min(r, g, b);
  const wide = top - least;
  if (!by || !wide) return [r, g, b];
  const at = top === r ? (g - b) / wide : top === g ? 2 + (b - r) / wide : 4 + (r - g) / wide;
  const h = (((at + by / 60) % 6) + 6) % 6;
  return [5, 3, 1].map((n) => { const k = (n + h) % 6; return top - wide * Math.max(0, Math.min(k, 4 - k, 1)); });
}

// How each ring is tilted and how it goes round. The solid ones keep close to
// the glass; the dotted ones are outside, and the last carries the voice.
const RINGS = [
  { size: 0.66, tilt: [1.15, 0.35], turns: 0.5, solid: true },
  { size: 0.70, tilt: [0.35, 1.05], turns: -0.4, solid: true },
  { size: 0.63, tilt: [1.35, -0.75], turns: 0.7, solid: true },
  { size: 0.82, tilt: [1.25, 0.30], turns: -0.6, dots: 90 },
  { size: 0.80, tilt: [0.95, -0.95], turns: 0.45, dots: 90 },
  { size: 0.87, tilt: [0.12, 0.10], turns: 0.25, dots: 110, voice: true },
];
const RING_PARTS = 180;

const LINE_VERTEX = `#version 300 es
precision highp float;
layout(location = 0) in vec3 from;
layout(location = 1) in vec3 to;
layout(location = 2) in vec2 along;
uniform mat3 turn;
uniform float size, stir, time, wide, voice;
uniform float heard[64];
out float across, depth, at;
${NOISE}
// The voice, bent round the ring. It's let down to nothing where its two ends meet.
float sound(float s) {
  float i = fract(s) * 63.0;
  int k = int(i);
  return mix(heard[k], heard[min(k + 1, 63)], fract(i)) * smoothstep(0.0, 0.06, s) * (1.0 - smoothstep(0.94, 1.0, s));
}
vec3 place(vec3 p, float s) {
  float r = size;
  if (stir > 0.0) r *= 1.0 + stir * snoise(p * 1.6 + vec3(0.0, 0.0, time));
  if (voice > 0.0) r += voice * sound(s);
  vec3 q = turn * p * r;
  return vec3(q.xy / (1.0 - 0.18 * q.z), q.z / size);
}
void main() {
  vec3 a = place(from, along.x), b = place(to, along.y);
  vec2 d = b.xy - a.xy;
  d /= max(length(d), 1e-5);
  float end = float(gl_VertexID & 1);
  across = float(gl_VertexID >> 1) * 2.0 - 1.0;
  vec3 c = mix(a, b, end);
  gl_Position = vec4(c.xy + vec2(-d.y, d.x) * across * wide, 0.0, 1.0);
  depth = c.z;
  at = mix(along.x, along.y, end);
}`;

const LINE_PIXEL = `#version 300 es
precision highp float;
in float across, depth, at;
uniform vec3 color;
uniform float bright, fine, tube, dots, full, half_;
out vec4 light;
void main() {
  float edge = fwidth(at * dots) * 2.0;       // before anything is left out: it's worked out from the pixels beside it
  if (depth * half_ < 0.0) discard;           // the half behind the glass is drawn before it, the rest after
  float off = (abs(across) - tube) * fine;
  float line = exp(-off * off);
  float glow = 0.34 * exp(-3.0 * abs(across)) * (1.0 - abs(across));
  if (dots > 0.0) {
    float d = abs(fract(at * dots) - 0.5) * 2.0;
    float on = 1.0 - smoothstep(full - edge, full + edge, d);
    line *= on;
    glow *= mix(0.45, 1.0, on);
  }
  float near = mix(0.30, 1.0, clamp(depth * 0.5 + 0.5, 0.0, 1.0));
  float a = clamp((line + glow) * bright * near, 0.0, 1.0);
  vec3 c = mix(color, vec3(1.0), 0.5 * line * near * min(bright, 1.0));
  light = vec4(c * a, a * 0.9);
}`;

const BODY_VERTEX = `#version 300 es
out vec2 uv;
void main() {
  uv = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.0 - 1.0;
  gl_Position = vec4(uv, 0.0, 1.0);
}`;

const BODY_PIXEL = `#version 300 es
precision highp float;
in vec2 uv;
uniform vec3 color;
uniform float time, core, aim, soft;
uniform int part;                             // 0 the glass, 1 the star
out vec4 light;
${NOISE}
vec4 over(vec4 a, vec4 b) { return a + b * (1.0 - a.a); }
vec4 glow(vec3 c, float a) { a = clamp(a, 0.0, 1.0); return vec4(c * a, a); }
float ray(vec2 p, float length_, float thin) {
  return exp(-abs(p.y) * thin) * exp(-abs(p.x) * length_) * (1.0 - smoothstep(0.6, 0.98, abs(p.x)));
}
vec4 glass(float r) {
  // A little dark behind it all, so the light shows over a white page too.
  vec4 c = glow(color * 0.05, 0.42 * (1.0 - smoothstep(0.45, 1.0, r)));
  float in_ = 1.0 - smoothstep(${GLASS} - soft, ${GLASS} + soft, r);
  if (in_ > 0.0) {
    vec3 n = vec3(uv / ${GLASS}, 0.0);
    n.z = sqrt(max(0.0, 1.0 - dot(n.xy, n.xy)));
    float swirl = 0.5 + 0.35 * snoise(n * 1.4 + vec3(0.0, time * 0.5, time)) + 0.15 * snoise(n * 3.1 - vec3(time));
    vec4 g = glow(color * mix(0.14, 0.55, swirl), 0.74);
    float rim = pow(1.0 - n.z, 2.6);
    g = over(glow(mix(color, vec3(0.85, 0.92, 1.0), 0.55), rim * 0.75), g);
    float shine = exp(-22.0 * dot(uv - vec2(-0.27, -0.33), uv - vec2(-0.27, -0.33)) / 0.36);
    float arc = smoothstep(0.80, 0.95, n.x * 0.62 + n.y * 0.62 + 0.12) * smoothstep(0.02, 0.35, rim);
    g = over(glow(vec3(0.90, 0.95, 1.0), 0.42 * shine + 0.35 * arc), g);
    c = over(g * in_, c);
  }
  return c;
}
vec4 star(float r) {
  float s = sin(aim), k = cos(aim);
  vec2 p = mat2(k, -s, s, k) * uv;
  float beat = core * (1.0 + 0.06 * snoise(vec3(time * 2.0, 0.0, 0.0)));
  float middle = beat * exp(-r * r * 130.0 / max(beat, 0.05));
  float round_ = beat * (0.75 * exp(-r * 7.5) + 0.12 * exp(-r * 4.0) * (1.0 - smoothstep(0.4, 1.0, r)));
  float rays = beat * (1.3 * ray(p, 1.7, 75.0) + 1.3 * ray(p.yx, 1.7, 75.0));
  vec2 q = mat2(0.7071, -0.7071, 0.7071, 0.7071) * p;
  rays += beat * 0.9 * (ray(q, 5.0, 85.0) + ray(q.yx, 5.0, 85.0));
  float a = middle * 1.6 + round_ + rays;
  return glow(mix(color, vec3(1.0), clamp(middle * 1.5 + rays * 0.55 + round_ * 0.5, 0.0, 1.0)), a);
}
void main() {
  float r = length(uv);
  light = part == 0 ? glass(r) : star(r);
}`;

// The net: a ball of triangles, as the lines between its corners, each once.
function net(cut) {
  const g = (1 + Math.sqrt(5)) / 2;
  const corners = [];
  for (const a of [-1, 1]) for (const b of [-g, g]) corners.push([0, a, b], [a, b, 0], [b, 0, a]);
  const apart = (p, q) => Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]);
  const next = (p, q) => apart(p, q) < 2.1;   // corners that share an edge are 2 apart
  const lines = new Map();
  const round = (p) => { const l = Math.hypot(...p); return p.map((v) => v / l); };
  const add = (p, q) => {
    const name = [p, q].map((v) => v.map((n) => Math.round(n * 1000) + 0).join()).sort().join("|");
    lines.set(name, [...p, ...q, 0, 0]);
  };
  for (let i = 0; i < 12; i++) for (let j = i + 1; j < 12; j++) for (let k = j + 1; k < 12; k++) {
    const [a, b, c] = [corners[i], corners[j], corners[k]];
    if (!next(a, b) || !next(b, c) || !next(a, c)) continue;
    const at = (u, v) => round([0, 1, 2].map((n) => a[n] + ((b[n] - a[n]) * u + (c[n] - a[n]) * v) / cut));
    for (let u = 0; u < cut; u++) for (let v = 0; u + v < cut; v++) {
      add(at(u, v), at(u + 1, v));
      add(at(u + 1, v), at(u, v + 1));
      add(at(u, v + 1), at(u, v));
    }
  }
  return [...lines.values()].flat();
}

function ring(parts) {
  const out = [];
  const at = (i) => [Math.cos((i / parts) * 2 * Math.PI), Math.sin((i / parts) * 2 * Math.PI), 0];
  for (let i = 0; i < parts; i++) out.push(...at(i), ...at(i + 1), i / parts, (i + 1) / parts);
  return out;
}

// Turned by z, then x, then y, as WebGL keeps it (a column at a time).
function turned(x, y, z) {
  const [cx, sx, cy, sy, cz, sz] = [x, y, z].flatMap((a) => [Math.cos(a), Math.sin(a)]);
  return [cy * cz + sy * sx * sz, cx * sz, -sy * cz + cy * sx * sz,
    -cy * sz + sy * sx * cz, cx * cz, sy * sz + cy * sx * cz,
    sy * cx, -sx, cy * cx];
}

// How loud the voice is just now, 0 to 1.
function loudness(wave) {
  if (!wave) return 0;
  return Math.min(1, 3.2 * Math.sqrt(wave.reduce((sum, s) => sum + s * s, 0) / wave.length));
}

class Face {
  // Throws if this Mac can't draw it; the page keeps the plain circle then.
  constructor(canvas, calm = false) {
    this.canvas = canvas;
    this.calm = calm;                         // the Mac is set to reduce motion
    this.now = { ...LOOKS.idle, color: [...LOOKS.idle.color] };
    this.loud = 0;
    this.heard = new Float32Array(64);
    this.last = 0;
    this.spun = 0;
    this.time = 0;
    const gl = canvas.getContext("webgl2", { alpha: true, premultipliedAlpha: true, antialias: true, depth: false });
    if (!gl) throw new Error("no WebGL2");
    this.gl = gl;
    this.line = this.program(LINE_VERTEX, LINE_PIXEL);
    this.body = this.program(BODY_VERTEX, BODY_PIXEL);
    this.net = this.lines(net(3));
    this.ring = this.lines(ring(RING_PARTS));
    this.nothing = gl.createVertexArray();
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  }

  program(vertex, pixel) {
    const gl = this.gl;
    const p = gl.createProgram();
    for (const [kind, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, pixel]]) {
      const s = gl.createShader(kind);
      gl.shaderSource(s, source);
      gl.compileShader(s);
      gl.attachShader(p, s);
      gl.deleteShader(s);
    }
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
      const why = gl.getAttachedShaders(p).map((s) => gl.getShaderInfoLog(s)).join(" ") + gl.getProgramInfoLog(p);
      throw new Error(`the drawing doesn't compile: ${why}`);
    }
    const at = {};
    for (let i = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS) - 1; i >= 0; i--) {
      const name = gl.getActiveUniform(p, i).name.replace("[0]", "");
      at[name] = gl.getUniformLocation(p, name);
    }
    return { p, at };
  }

  lines(numbers) {
    const gl = this.gl;
    const shape = gl.createVertexArray();
    gl.bindVertexArray(shape);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(numbers), gl.STATIC_DRAW);
    for (const [i, size, from] of [[0, 3, 0], [1, 3, 12], [2, 2, 24]]) {
      gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(i, size, gl.FLOAT, false, 32, from);
      gl.vertexAttribDivisor(i, 1);
    }
    return { shape, count: numbers.length / 8 };
  }

  set(program, values) {
    const gl = this.gl;
    for (const [name, v] of Object.entries(values)) {
      const at = program.at[name];
      if (name === "turn") gl.uniformMatrix3fv(at, false, v);
      else if (name === "color") gl.uniform3fv(at, v);
      else if (name === "heard") gl.uniform1fv(at, v);
      else if (name === "part") gl.uniform1i(at, v);
      else gl.uniform1f(at, v);
    }
  }

  // A step toward how it should look. True once it's there.
  glide(mood, wave, seconds, color) {
    const is = Object.hasOwn(LOOKS, mood) ? mood : "idle";
    const to = PLAIN.includes(is) ? { ...LOOKS[is], color: hued(LOOKS[is].color, color - BLUE) } : LOOKS[is];
    const step = 1 - Math.exp(-seconds * 5);
    let left = 0;
    const near = (from, want) => { left = Math.max(left, Math.abs(want - from)); return from + (want - from) * step; };
    for (const k of Object.keys(to)) {
      this.now[k] = k === "color" ? to.color.map((c, i) => near(this.now.color[i], c)) : near(this.now[k], to[k]);
    }
    const loud = loudness(wave);
    this.loud += (loud - this.loud) * (1 - Math.exp(-seconds * (loud > this.loud ? 30 : 9)));    // up fast, down slower
    for (let i = 0; i < 64; i++) this.heard[i] += ((wave ? wave[i] : 0) - this.heard[i]) * (1 - Math.exp(-seconds * 25));
    return left < 0.01 && this.loud < 0.01;
  }

  // Draws it as it is at `ms`. True if it has settled, so nothing is lost by
  // drawing the next one later.
  draw(ms, mood, wave, { color: picked = BLUE, speed = 100 } = {}) {
    const gl = this.gl;
    const seconds = this.last ? Math.min(0.25, Math.max(0, (ms - this.last) / 1000)) : 0;
    this.last = ms;
    const settled = this.glide(mood, wave, seconds, picked);
    const { color, spin, stir, core, rings, dots } = this.now;
    const pace = (this.calm ? 0.15 * Math.min(1, speed / 100) : speed / 100);
    const loud = this.loud * (this.calm ? 0.3 : 1);
    this.spun += seconds * spin * pace;
    this.time = (this.time + seconds * (0.15 + spin * 0.5) * pace) % AGAIN;

    const px = Math.max(1, Math.round(this.canvas.clientWidth * (globalThis.devicePixelRatio || 1)));
    if (this.canvas.width !== px) this.canvas.width = this.canvas.height = px;
    gl.viewport(0, 0, px, px);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    const point = 2 / Math.max(1, this.canvas.clientWidth);     // one point on the screen, in this drawing's sizes

    this.rings(-1, color, rings, dots, loud, point);
    this.fill(0, { color, time: this.time, soft: point * 0.7 });
    this.start(this.line, this.net);
    this.set(this.line, { color, time: this.time * 2, stir: stir + 0.22 * loud, voice: 0, wide: 4.5 * point,
      fine: 5.5, tube: 0, dots: 0, full: 1, half_: 0 });
    for (const [size, bright, way] of [[NET * 0.66, 0.30, -1.3], [NET, 0.72, 1]]) {
      this.set(this.line, { size: size * (1 + 0.05 * loud), bright: bright * (0.8 + 0.5 * loud) * (0.4 + 0.6 * Math.min(1, core)),
        turn: turned(0.35, this.spun * way, 0.2) });
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.net.count);
    }
    this.rings(1, color, rings, dots, loud, point);
    this.fill(1, { color, time: this.time, core: core * (0.8 + 0.9 * loud), aim: (0.12 + this.spun * 0.35) % (2 * Math.PI) });
    return settled;
  }

  start(program, lines) {
    this.gl.useProgram(program.p);
    this.gl.bindVertexArray(lines.shape);
  }

  fill(part, values) {
    const gl = this.gl;
    gl.useProgram(this.body.p);
    gl.bindVertexArray(this.nothing);
    this.set(this.body, { part, ...values });
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  rings(half_, color, bright, full, loud, point) {
    this.start(this.line, this.ring);
    this.set(this.line, { color, half_, stir: 0, time: 0, heard: this.heard });
    for (const r of RINGS) {
      this.set(this.line, {
        turn: turned(r.tilt[0] + 0.25 * Math.sin(this.spun * r.turns), r.tilt[1] + this.spun * r.turns, this.spun * r.turns),
        size: r.size, voice: r.voice ? 0.16 * Math.min(1, loud * 2) : 0,
        bright: bright * (r.solid ? 0.42 : 0.85), wide: (r.solid ? 7 : 8) * point, fine: 8,
        tube: r.solid ? 0.32 : 0, dots: r.dots || 0, full,
      });
      this.gl.drawArraysInstanced(this.gl.TRIANGLE_STRIP, 0, 4, this.ring.count);
    }
  }
}
