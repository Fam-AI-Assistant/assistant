// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later

/// How the orb is drawn: the Mac's face (orb/face.js), for Metal. The noise in
/// it is its makers' own (OrbNoise.swift). It's put together while the app runs,
/// so it needs nothing of Xcode's that has to be downloaded apart.
///
/// Sizes are in halves of the picture: 1 is from the middle to the edge.
enum OrbShaders {
    static let glass = 0.56

    /// `OrbLines` and `OrbBody` in OrbView.swift have the same shape as the two here.
    static let source = """
    #include <metal_stdlib>
    using namespace metal;
    typedef float2 vec2;
    typedef float3 vec3;
    typedef float4 vec4;

    """ + OrbNoise.source + """

    struct Lines { float3x3 turn; float4 color; float size, stir, time, wide, voice, bright, fine, tube, dots, full, side; };
    struct Body { float4 color; float time, core, aim, soft; int part; };
    struct Piece { packed_float3 from, to; packed_float2 along; };
    struct LineAt { float4 place [[position]]; float across, depth, at; };
    struct BodyAt { float4 place [[position]]; float2 uv; };

    // The voice, bent round the ring. It's let down to nothing where its two ends meet.
    float sound(float s, constant float *heard) {
      float i = fract(s) * 63.0;
      int k = int(i);
      return mix(heard[k], heard[min(k + 1, 63)], fract(i)) * smoothstep(0.0, 0.06, s) * (1.0 - smoothstep(0.94, 1.0, s));
    }
    float3 placed(float3 p, float s, constant Lines &u, constant float *heard) {
      float r = u.size;
      if (u.stir > 0.0) r *= 1.0 + u.stir * snoise(p * 1.6 + float3(0.0, 0.0, u.time));
      if (u.voice > 0.0) r += u.voice * sound(s, heard);
      float3 q = u.turn * p * r;
      return float3(q.xy / (1.0 - 0.18 * q.z), q.z / u.size);
    }
    vertex LineAt line_corner(uint v [[vertex_id]], uint i [[instance_id]], constant Piece *pieces [[buffer(0)]],
                              constant Lines &u [[buffer(1)]], constant float *heard [[buffer(2)]]) {
      constant Piece &p = pieces[i];
      float3 a = placed(float3(p.from), p.along[0], u, heard), b = placed(float3(p.to), p.along[1], u, heard);
      float2 d = b.xy - a.xy;
      d /= max(length(d), 1e-5);
      float end = float(v & 1);
      LineAt out;
      out.across = float(v >> 1) * 2.0 - 1.0;
      float3 c = mix(a, b, end);
      out.place = float4(c.xy + float2(-d.y, d.x) * out.across * u.wide, 0.0, 1.0);
      out.depth = c.z;
      out.at = mix(p.along[0], p.along[1], end);
      return out;
    }
    fragment float4 line_light(LineAt in [[stage_in]], constant Lines &u [[buffer(1)]]) {
      float edge = fwidth(in.at * u.dots) * 2.0;    // before anything is left out: it's worked out from the pixels beside it
      if (in.depth * u.side < 0.0) discard_fragment();     // the half behind the glass is drawn before it, the rest after
      float off = (abs(in.across) - u.tube) * u.fine;
      float line = exp(-off * off);
      float glow = 0.34 * exp(-3.0 * abs(in.across)) * (1.0 - abs(in.across));
      if (u.dots > 0.0) {
        float d = abs(fract(in.at * u.dots) - 0.5) * 2.0;
        float on = 1.0 - smoothstep(u.full - edge, u.full + edge, d);
        line *= on;
        glow *= mix(0.45, 1.0, on);
      }
      float near = mix(0.30, 1.0, clamp(in.depth * 0.5 + 0.5, 0.0, 1.0));
      float a = clamp((line + glow) * u.bright * near, 0.0, 1.0);
      float3 c = mix(u.color.rgb, float3(1.0), 0.5 * line * near * min(u.bright, 1.0));
      return float4(c * a, a * 0.9);
    }

    vertex BodyAt body_corner(uint v [[vertex_id]]) {
      BodyAt out;
      out.uv = float2(v & 1, v >> 1) * 2.0 - 1.0;
      out.place = float4(out.uv, 0.0, 1.0);
      return out;
    }
    float4 over(float4 a, float4 b) { return a + b * (1.0 - a.a); }
    float4 glow(float3 c, float a) { a = clamp(a, 0.0, 1.0); return float4(c * a, a); }
    float ray(float2 p, float reach, float thin) {
      return exp(-abs(p.y) * thin) * exp(-abs(p.x) * reach) * (1.0 - smoothstep(0.6, 0.98, abs(p.x)));
    }
    float4 glass(float2 uv, float r, constant Body &u) {
      // A little of its own color behind it all, so the light shows over a white page too.
      float4 c = glow(u.color.rgb * 0.6, 0.34 * (1.0 - smoothstep(0.45, 1.0, r)));
      float inside = 1.0 - smoothstep(\(glass) - u.soft, \(glass) + u.soft, r);
      if (inside > 0.0) {
        float3 n = float3(uv / \(glass), 0.0);
        n.z = sqrt(max(0.0, 1.0 - dot(n.xy, n.xy)));
        float swirl = 0.5 + 0.35 * snoise(n * 1.4 + float3(0.0, u.time * 0.5, u.time)) + 0.15 * snoise(n * 3.1 - float3(u.time));
        float4 g = glow(u.color.rgb * mix(0.14, 0.55, swirl), 0.74);
        float rim = pow(1.0 - n.z, 2.6);
        g = over(glow(mix(u.color.rgb, float3(0.85, 0.92, 1.0), 0.55), rim * 0.75), g);
        float2 from = uv - float2(-0.27, -0.33);
        float shine = exp(-22.0 * dot(from, from) / 0.36);
        float arc = smoothstep(0.80, 0.95, n.x * 0.62 + n.y * 0.62 + 0.12) * smoothstep(0.02, 0.35, rim);
        g = over(glow(float3(0.90, 0.95, 1.0), 0.42 * shine + 0.35 * arc), g);
        c = over(g * inside, c);
      }
      return c;
    }
    float4 star(float2 uv, float r, constant Body &u) {
      float s = sin(u.aim), k = cos(u.aim);
      float2 p = float2x2(float2(k, -s), float2(s, k)) * uv;
      float beat = u.core * (1.0 + 0.06 * snoise(float3(u.time * 2.0, 0.0, 0.0)));
      float middle = beat * exp(-r * r * 130.0 / max(beat, 0.05));
      float around = beat * (0.75 * exp(-r * 7.5) + 0.12 * exp(-r * 4.0) * (1.0 - smoothstep(0.4, 1.0, r)));
      float rays = beat * (1.3 * ray(p, 1.7, 75.0) + 1.3 * ray(p.yx, 1.7, 75.0));
      float2 q = float2x2(float2(0.7071, -0.7071), float2(0.7071, 0.7071)) * p;
      rays += beat * 0.9 * (ray(q, 5.0, 85.0) + ray(q.yx, 5.0, 85.0));
      float a = middle * 1.6 + around + rays;
      return glow(mix(u.color.rgb, float3(1.0), clamp(middle * 1.5 + rays * 0.55 + around * 0.5, 0.0, 1.0)), a);
    }
    fragment float4 body_light(BodyAt in [[stage_in]], constant Body &u [[buffer(1)]]) {
      float r = length(in.uv);
      return u.part == 0 ? glass(in.uv, r, u) : star(in.uv, r, u);
    }
    """
}
