// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import MetalKit
import XCTest
@testable import AssistantApp

final class OrbTests: XCTestCase {
    func testWhatItsDoing() {
        XCTAssertEqual(OrbMood.now(listening: true, speaking: true, thinking: true, reachable: false), .listening)
        XCTAssertEqual(OrbMood.now(listening: false, speaking: true, thinking: true, reachable: true), .speaking)
        XCTAssertEqual(OrbMood.now(listening: false, speaking: false, thinking: true, reachable: false), .thinking)
        XCTAssertEqual(OrbMood.now(listening: false, speaking: false, thinking: false, reachable: true), .idle)
        XCTAssertEqual(OrbMood.now(listening: false, speaking: false, thinking: false, reachable: false), .off)
        XCTAssertEqual(OrbMood.now(listening: false, speaking: false, thinking: false, reachable: true, alert: true), .alert)
        XCTAssertEqual(OrbMood.now(listening: false, speaking: false, thinking: false, reachable: false, alert: true), .off)
        XCTAssertEqual(Set(OrbLook.all.keys), Set(OrbMood.allCases))
    }

    func testItGlidesToEachLookAndSettles() {
        var orb = OrbMotion()
        orb.step(.thinking, nil, seconds: 0.016, calm: false)
        XCTAssertFalse(orb.settled)
        XCTAssertLessThan(orb.look.apart(from: OrbLook.all[.idle]!), 0.2)
        for _ in 0..<200 { orb.step(.thinking, nil, seconds: 0.033, calm: false) }
        XCTAssertTrue(orb.settled)
        XCTAssertLessThan(orb.look.apart(from: OrbLook.all[.thinking]!), 0.01)
        var calm = OrbMotion(), quick = OrbMotion()
        for _ in 0..<50 { calm.step(.thinking, nil, seconds: 0.033, calm: true); quick.step(.thinking, nil, seconds: 0.033, calm: false) }
        XCTAssertLessThan(calm.spun, quick.spun / 3)
    }

    func testItMovesWithTheVoice() {
        XCTAssertEqual(OrbMotion.loudness(nil), 0)
        XCTAssertEqual(OrbMotion.loudness([Float](repeating: 0, count: 64)), 0)
        XCTAssertEqual(OrbMotion.loudness([Float](repeating: 1, count: 64)), 1)
        for level: Float in [0, 0.5, 1] { XCTAssertEqual(OrbMotion.loudness(OrbMotion.hum(level, at: 3)), level, accuracy: 0.05) }
        var orb = OrbMotion()
        for _ in 0..<10 { orb.step(.speaking, OrbMotion.hum(1, at: 0), seconds: 0.033, calm: false) }
        XCTAssertGreaterThan(orb.loud, 0.8)
        XCTAssertFalse(orb.settled)
        orb.step(.speaking, [1, 2, 3], seconds: 0.033, calm: false)              // not as many as it has points: as if quiet
        XCTAssertLessThan(orb.loud, 0.8)
    }

    func testTheSoundBeingHeardIsWhatItDraws() {
        var pcm = Data()
        for n in 0..<2400 { withUnsafeBytes(of: Int16(n < 1200 ? 0 : 16384).littleEndian) { pcm.append(contentsOf: $0) } }
        XCTAssertNil(SoundStream.wave(pcm, at: 0, long: 3200))
        XCTAssertNil(SoundStream.wave(pcm, at: 100, long: 3200))
        XCTAssertEqual(SoundStream.wave(pcm, at: 2400, long: 2000), [Float](repeating: 0, count: 64))
        XCTAssertEqual(SoundStream.wave(pcm, at: 4800, long: 2000), [Float](repeating: 0.5, count: 64))
        XCTAssertEqual(SoundStream.wave(pcm, at: 9000, long: 6000)?.count, 64)    // said to be past its end
    }

    @MainActor
    func testItsReallyDrawn() throws {
        guard MTLCreateSystemDefaultDevice() != nil else { throw XCTSkip("no way to draw here") }
        let orb = try XCTUnwrap(OrbRenderer.make()), size = 200
        let t = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: OrbRenderer.format, width: size, height: size, mipmapped: false)
        t.usage = .renderTarget
        let into = try XCTUnwrap(orb.device.makeTexture(descriptor: t))
        (t.textureType, t.sampleCount, t.storageMode) = (.type2DMultisample, OrbRenderer.samples, .private)
        let pass = MTLRenderPassDescriptor()
        pass.colorAttachments[0].texture = orb.device.makeTexture(descriptor: t)
        pass.colorAttachments[0].resolveTexture = into
        (pass.colorAttachments[0].loadAction, pass.colorAttachments[0].storeAction) = (.clear, .multisampleResolve)
        pass.colorAttachments[0].clearColor = MTLClearColor(red: 0, green: 0, blue: 0, alpha: 0)
        let work = try XCTUnwrap(orb.queue.makeCommandBuffer())
        orb.draw(pass, work, point: 2 / Float(size))
        work.commit()
        work.waitUntilCompleted()
        XCTAssertNil(work.error)
        var all = [UInt8](repeating: 0, count: size * size * 4)
        into.getBytes(&all, bytesPerRow: size * 4, from: MTLRegionMake2D(0, 0, size, size), mipmapLevel: 0)
        func pixel(_ x: Int, _ y: Int) -> [UInt8] { Array(all[(y * size + x) * 4..<(y * size + x) * 4 + 4]) }
        XCTAssertEqual(pixel(0, 0), [0, 0, 0, 0])                                // nothing round it
        XCTAssertGreaterThan(pixel(100, 100)[3], 60)
        func sum(_ part: Int) -> Int { stride(from: part, to: all.count, by: 4).reduce(0) { $0 + Int(all[$1]) } }
        XCTAssertGreaterThan(sum(0), sum(2) * 3 / 2)                             // blue, not red
    }
}
