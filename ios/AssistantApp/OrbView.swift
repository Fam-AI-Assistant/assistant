// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import MetalKit
import simd
import SwiftUI

/// What the orb says the assistant is doing, by its color and how it moves.
enum OrbMood: String, CaseIterable {
    case idle, listening, thinking, speaking, alert, off

    /// What's going on this moment comes first: them talking, then the answer
    /// being heard, then work on one.
    static func now(listening: Bool, speaking: Bool, thinking: Bool, reachable: Bool, alert: Bool = false) -> OrbMood {
        listening ? .listening : speaking ? .speaking : thinking ? .thinking : !reachable ? .off : alert ? .alert : .idle
    }

    var words: String {
        switch self {
        case .idle: return "Ready"
        case .listening: return "Listening"
        case .thinking: return "Working on it"
        case .speaking: return "Speaking"
        case .alert: return "Something needs you"
        case .off: return "Out of reach"
        }
    }
}

/// How it looks doing each thing. The same numbers as the Mac's (LOOKS in orb/face.js).
struct OrbLook: Equatable {
    var color: SIMD3<Float>
    var spin, stir, core, rings, dots: Float

    static let all: [OrbMood: OrbLook] = [
        .idle: OrbLook(color: [0.16, 0.52, 1.0], spin: 0.10, stir: 0.03, core: 0.80, rings: 0.95, dots: 0.22),
        .listening: OrbLook(color: [0.16, 0.60, 1.0], spin: 0.35, stir: 0.08, core: 1.0, rings: 1.25, dots: 0.45),
        .thinking: OrbLook(color: [1.0, 0.60, 0.14], spin: 0.90, stir: 0.05, core: 0.90, rings: 1.6, dots: 0.86),
        .speaking: OrbLook(color: [0.16, 0.53, 1.0], spin: 0.30, stir: 0.04, core: 1.05, rings: 1.25, dots: 0.60),
        .alert: OrbLook(color: [1.0, 0.17, 0.20], spin: 0.55, stir: 0.06, core: 1.1, rings: 1.3, dots: 0.30),
        .off: OrbLook(color: [0.42, 0.47, 0.54], spin: 0.0, stir: 0.0, core: 0.12, rings: 0.4, dots: 0.22),
    ]

    fileprivate var numbers: [Float] { [color.x, color.y, color.z, spin, stir, core, rings, dots] }

    /// Part of the way to another.
    func toward(_ to: OrbLook, _ step: Float) -> OrbLook {
        let n = zip(numbers, to.numbers).map { $0 + ($1 - $0) * step }
        return OrbLook(color: [n[0], n[1], n[2]], spin: n[3], stir: n[4], core: n[5], rings: n[6], dots: n[7])
    }

    func apart(from other: OrbLook) -> Float { zip(numbers, other.numbers).map { abs($0 - $1) }.max() ?? 0 }
}

/// Where the orb is in its movements. Every number glides from one look to the next.
struct OrbMotion {
    static let points = 64
    /// The noise is back where it began by then, everywhere it's used.
    static let again: Float = 1734

    private(set) var look = OrbLook.all[.idle]!
    private(set) var loud: Float = 0
    private(set) var heard = [Float](repeating: 0, count: OrbMotion.points)
    private(set) var spun: Float = 0
    private(set) var time: Float = 0
    /// Nothing is lost by drawing the next one later.
    private(set) var settled = false

    /// How loud the voice is just now, 0 to 1.
    static func loudness(_ wave: [Float]?) -> Float {
        guard let wave, !wave.isEmpty else { return 0 }
        return min(1, 3.2 * (wave.reduce(0) { $0 + $1 * $1 } / Float(wave.count)).squareRoot())
    }

    /// A wave as loud as they're talking. The microphone gives only how loud it is.
    static func hum(_ level: Float, at time: Double) -> [Float] {
        let loud = min(1, max(0, level)) * 0.44
        return (0..<points).map { i in
            let part = Double(i) / Double(points) * 2 * .pi
            return loud * Float(0.7 * sin(5 * part + time * 7) + 0.7 * sin(8 * part - time * 5))
        }
    }

    mutating func step(_ mood: OrbMood, _ wave: [Float]?, seconds: Float, calm: Bool) {
        let seconds = min(0.25, max(0, seconds)), to = OrbLook.all[mood]!, wave = wave?.count == OrbMotion.points ? wave : nil
        let left = look.apart(from: to), now = OrbMotion.loudness(wave)
        look = look.toward(to, 1 - exp(-seconds * 5))
        loud += (now - loud) * (1 - exp(-seconds * (now > loud ? 30 : 9)))           // up fast, down slower
        for i in heard.indices { heard[i] += ((wave?[i] ?? 0) - heard[i]) * (1 - exp(-seconds * 25)) }
        let pace: Float = calm ? 0.15 : 1
        spun += seconds * look.spin * pace
        time = (time + seconds * (0.15 + look.spin * 0.5) * pace).truncatingRemainder(dividingBy: OrbMotion.again)
        settled = left < 0.01 && loud < 0.01
    }
}

/// The lines it's made of, each once: eight numbers, its two ends and how far round each is.
enum OrbShape {
    /// The net: a ball of triangles, as the lines between its corners.
    static func net(_ cut: Int) -> [Float] {
        let g = (1 + Float(5).squareRoot()) / 2
        var corners: [SIMD3<Float>] = []
        for a: Float in [-1, 1] { for b in [-g, g] { corners += [[0, a, b], [a, b, 0], [b, 0, a]] } }
        var known = Set<[Int]>(), out: [Float] = []
        func add(_ p: SIMD3<Float>, _ q: SIMD3<Float>) {
            let ends = [p, q].map { v in [v.x, v.y, v.z].map { Int(($0 * 1000).rounded()) } }.sorted { $0.lexicographicallyPrecedes($1) }
            guard known.insert(ends[0] + ends[1]).inserted else { return }
            out += [p.x, p.y, p.z, q.x, q.y, q.z, 0, 0]
        }
        func next(_ p: SIMD3<Float>, _ q: SIMD3<Float>) -> Bool { simd_distance(p, q) < 2.1 }       // corners that share an edge are 2 apart
        for i in 0..<12 { for j in (i + 1)..<12 where next(corners[i], corners[j]) { for k in (j + 1)..<12 {
            let (a, b, c) = (corners[i], corners[j], corners[k])
            guard next(b, c), next(a, c) else { continue }
            func at(_ u: Int, _ v: Int) -> SIMD3<Float> { simd_normalize(a + ((b - a) * Float(u) + (c - a) * Float(v)) / Float(cut)) }
            for u in 0..<cut { for v in 0..<(cut - u) {
                add(at(u, v), at(u + 1, v))
                add(at(u + 1, v), at(u, v + 1))
                add(at(u, v + 1), at(u, v))
            } }
        } } }
        return out
    }

    static func ring(_ parts: Int) -> [Float] {
        var out: [Float] = []
        for i in 0..<parts {
            let from = Float(i) / Float(parts), to = Float(i + 1) / Float(parts)
            for part in [from, to] { out += [cos(part * 2 * .pi), sin(part * 2 * .pi), 0] }
            out += [from, to]
        }
        return out
    }

    /// Turned by z, then x, then y.
    static func turned(_ x: Float, _ y: Float, _ z: Float) -> simd_float3x3 {
        let (cx, sx, cy, sy, cz, sz) = (cos(x), sin(x), cos(y), sin(y), cos(z), sin(z))
        let a = SIMD3<Float>(cy * cz + sy * sx * sz, cx * sz, cy * sx * sz - sy * cz)
        let b = SIMD3<Float>(sy * sx * cz - cy * sz, cx * cz, sy * sz + cy * sx * cz)
        return simd_float3x3(a, b, SIMD3<Float>(sy * cx, -sx, cy * cx))
    }

    /// How each ring is tilted and goes round. The solid ones keep close to the
    /// glass; the dotted ones are outside, and the last carries the voice.
    struct Ring { let size, x, y, turns, dots: Float; var voice = false }
    static let rings = [
        Ring(size: 0.66, x: 1.15, y: 0.35, turns: 0.5, dots: 0), Ring(size: 0.70, x: 0.35, y: 1.05, turns: -0.4, dots: 0),
        Ring(size: 0.63, x: 1.35, y: -0.75, turns: 0.7, dots: 0), Ring(size: 0.82, x: 1.25, y: 0.30, turns: -0.6, dots: 90),
        Ring(size: 0.80, x: 0.95, y: -0.95, turns: 0.45, dots: 90), Ring(size: 0.87, x: 0.12, y: 0.10, turns: 0.25, dots: 110, voice: true),
    ]
}

private struct OrbLines {
    var turn = matrix_identity_float3x3
    var color = SIMD4<Float>()
    var size: Float = 0, stir: Float = 0, time: Float = 0, wide: Float = 0, voice: Float = 0, bright: Float = 0
    var fine: Float = 8, tube: Float = 0, dots: Float = 0, full: Float = 1, side: Float = 0
}

private struct OrbBody {
    var color = SIMD4<Float>()
    var time: Float = 0, core: Float = 0, aim: Float = 0, soft: Float = 0
    var part: Int32 = 0
}

/// Draws it. Nil from `init` when this phone can't, and a plain circle stands in.
final class OrbRenderer: NSObject, MTKViewDelegate {
    static let format = MTLPixelFormat.bgra8Unorm, samples = 4
    static let net: Float = 0.485, ringParts = 180

    let device: MTLDevice
    let queue: MTLCommandQueue
    private let lines, body: MTLRenderPipelineState
    private let netLines, ringLines: MTLBuffer
    private let netCount, ringCount: Int
    private(set) var motion = OrbMotion()
    private var last: CFTimeInterval?

    var mood = OrbMood.idle
    var calm = false
    var wave: () -> [Float]? = { nil }

    override init() { fatalError("use make()") }

    static func make() -> OrbRenderer? { try? OrbRenderer(on: MTLCreateSystemDefaultDevice()) }

    struct CantDraw: Error {}

    init(on device: MTLDevice?) throws {
        guard let device, let queue = device.makeCommandQueue(), device.supportsTextureSampleCount(OrbRenderer.samples) else { throw CantDraw() }
        let library = try device.makeLibrary(source: OrbShaders.source, options: nil)
        func pipeline(_ corner: String, _ light: String) throws -> MTLRenderPipelineState {
            let d = MTLRenderPipelineDescriptor()
            (d.vertexFunction, d.fragmentFunction) = (library.makeFunction(name: corner), library.makeFunction(name: light))
            d.rasterSampleCount = OrbRenderer.samples
            let c = d.colorAttachments[0]!
            (c.pixelFormat, c.isBlendingEnabled) = (OrbRenderer.format, true)
            (c.sourceRGBBlendFactor, c.sourceAlphaBlendFactor) = (.one, .one)
            (c.destinationRGBBlendFactor, c.destinationAlphaBlendFactor) = (.oneMinusSourceAlpha, .oneMinusSourceAlpha)
            return try device.makeRenderPipelineState(descriptor: d)
        }
        func buffer(_ n: [Float]) throws -> MTLBuffer {
            guard let b = device.makeBuffer(bytes: n, length: n.count * 4) else { throw CantDraw() }
            return b
        }
        let net = OrbShape.net(3), ring = OrbShape.ring(OrbRenderer.ringParts)
        (self.device, self.queue) = (device, queue)
        (lines, body) = (try pipeline("line_corner", "line_light"), try pipeline("body_corner", "body_light"))
        (netLines, ringLines, netCount, ringCount) = (try buffer(net), try buffer(ring), net.count / 8, ring.count / 8)
        super.init()
    }

    func mtkView(_ view: MTKView, drawableSizeWillChange size: CGSize) {}

    func draw(in view: MTKView) {
        // iOS stops an app that draws while it isn't on the screen.
        guard UIApplication.shared.applicationState != .background, let pass = view.currentRenderPassDescriptor, let onto = view.currentDrawable,
              let work = queue.makeCommandBuffer() else { return }
        let now = CACurrentMediaTime()
        motion.step(mood, wave(), seconds: Float(now - (last ?? now)), calm: calm)
        last = now
        draw(pass, work, point: 2 / Float(max(1, view.bounds.width)))
        work.present(onto)
        work.commit()
        let slow = motion.settled && (mood == .idle || mood == .off)
        let rate = slow ? 10 : 60
        if view.preferredFramesPerSecond != rate { view.preferredFramesPerSecond = rate }
    }

    /// `point`: one point on the screen, in the drawing's own sizes.
    func draw(_ pass: MTLRenderPassDescriptor, _ work: MTLCommandBuffer, point: Float) {
        guard let e = work.makeRenderCommandEncoder(descriptor: pass) else { return }
        let look = motion.look, color = SIMD4(look.color, 1), loud = motion.loud * (calm ? 0.3 : 1)
        func run(_ u: OrbLines, _ pieces: MTLBuffer, _ count: Int) {
            var u = u
            e.setRenderPipelineState(lines)
            e.setVertexBuffer(pieces, offset: 0, index: 0)
            e.setVertexBytes(&u, length: MemoryLayout<OrbLines>.stride, index: 1)
            e.setVertexBytes(motion.heard, length: OrbMotion.points * 4, index: 2)
            e.setFragmentBytes(&u, length: MemoryLayout<OrbLines>.stride, index: 1)
            e.drawPrimitives(type: .triangleStrip, vertexStart: 0, vertexCount: 4, instanceCount: count)
        }
        func rings(side: Float) {
            for r in OrbShape.rings {
                let solid = r.dots == 0, turn = motion.spun * r.turns
                run(OrbLines(turn: OrbShape.turned(r.x + 0.25 * sin(turn), r.y + turn, turn), color: color, size: r.size,
                             wide: (solid ? 7 : 8) * point, voice: r.voice ? 0.16 * min(1, loud * 2) : 0,
                             bright: look.rings * (solid ? 0.42 : 0.85), tube: solid ? 0.32 : 0, dots: r.dots, full: look.dots, side: side),
                    ringLines, ringCount)
            }
        }
        func fill(_ b: OrbBody) {
            var b = b
            e.setRenderPipelineState(body)
            e.setFragmentBytes(&b, length: MemoryLayout<OrbBody>.stride, index: 1)
            e.drawPrimitives(type: .triangleStrip, vertexStart: 0, vertexCount: 4)
        }
        rings(side: -1)
        fill(OrbBody(color: color, time: motion.time, soft: point * 0.7))
        for (size, bright, way) in [(OrbRenderer.net * 0.66, Float(0.30), Float(-1.3)), (OrbRenderer.net, 0.72, 1)] {
            run(OrbLines(turn: OrbShape.turned(0.35, motion.spun * way, 0.2), color: color, size: size * (1 + 0.05 * loud),
                         stir: look.stir + 0.22 * loud, time: motion.time * 2, wide: 4.5 * point,
                         bright: bright * (0.8 + 0.5 * loud) * (0.4 + 0.6 * min(1, look.core)), fine: 5.5), netLines, netCount)
        }
        rings(side: 1)
        fill(OrbBody(color: color, time: motion.time, core: look.core * (0.8 + 0.9 * loud),
                     aim: (0.12 + motion.spun * 0.35).truncatingRemainder(dividingBy: 2 * .pi), part: 1))
        e.endEncoding()
    }
}

/// The orb. `wave` is the sound being heard at this moment, if there is any.
struct OrbView: View {
    let mood: OrbMood
    let wave: () -> [Float]?
    @Environment(\.accessibilityReduceMotion) private var calm
    /// Made once for each orb there is, not each time one is drawn afresh.
    private final class Kept: ObservableObject { let renderer = OrbRenderer.make() }
    @StateObject private var kept = Kept()

    var body: some View {
        Group {
            if let renderer = kept.renderer { OrbCanvas(renderer: renderer, mood: mood, calm: calm, wave: wave) } else {
                let c = OrbLook.all[mood]!.color
                Circle().fill(Color(red: Double(c.x), green: Double(c.y), blue: Double(c.z)).gradient).scaleEffect(OrbShaders.glass)
            }
        }
        .aspectRatio(1, contentMode: .fit)
    }
}

private struct OrbCanvas: UIViewRepresentable {
    let renderer: OrbRenderer
    let mood: OrbMood
    let calm: Bool
    let wave: () -> [Float]?

    func makeUIView(context: Context) -> MTKView {
        let v = MTKView(frame: .zero, device: renderer.device)
        (v.colorPixelFormat, v.sampleCount) = (OrbRenderer.format, OrbRenderer.samples)
        v.clearColor = MTLClearColor(red: 0, green: 0, blue: 0, alpha: 0)
        (v.isOpaque, v.backgroundColor, v.isUserInteractionEnabled) = (false, .clear, false)
        v.delegate = renderer
        return v
    }

    func updateUIView(_ v: MTKView, context: Context) { (renderer.mood, renderer.calm, renderer.wave) = (mood, calm, wave) }
}
