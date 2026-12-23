// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI
import XCTest
@testable import AssistantApp

@MainActor
final class FloatLayoutTests: XCTestCase {
    private func places(_ width: CGFloat, _ height: CGFloat, up: Bool, bottom: CGFloat = 200) -> FloatStack.Places {
        FloatStack.places(in: CGSize(width: width, height: height), isUp: up) { _ in bottom }
    }

    func testNothingIsEverOverAnythingElse() {
        for (w, h) in [(320.0, 480.0), (375, 667), (440, 956), (744, 1133), (834, 1194), (1376, 1032)] {
            for bottom in [90.0, 200, 430, 2000] {
                let p = places(w, h, up: true, bottom: bottom), all = CGRect(x: 0, y: 0, width: w, height: h)
                XCTAssertTrue(p.up.intersection(p.bottom).isEmpty, "\(w)x\(h), \(bottom)")
                XCTAssertTrue(p.said.intersection(p.bottom).isEmpty)
                for r in [p.said, p.up, p.bottom] { XCTAssertTrue(all.contains(r)) }
                if w >= FloatStack.wide { XCTAssertTrue(p.up.intersection(p.said).isEmpty) } else { XCTAssertEqual(p.up, p.said) }
            }
        }
    }

    func testBesideTheConversationWhereTheresRoom() {
        let wide = places(1194, 834, up: true)
        XCTAssertEqual(wide.up.height, 834)
        XCTAssertGreaterThan(wide.up.width, wide.said.width)
        XCTAssertEqual(wide.bottom.width, wide.said.width)
        XCTAssertEqual(places(1194, 834, up: false).said.width, 1194)
        XCTAssertEqual(places(390, 700, up: true).up, CGRect(x: 0, y: 0, width: 390, height: 500))
    }

    /// The real thing, measured: a view for each part, and where it ended up.
    func testTheBottomPartStaysTheSameViewWhenSomethingComesUp() async {
        final class Seen: ObservableObject { @Published var up = false; var came = 0; var frames: [String: CGRect] = [:] }
        struct Part: View {
            let name: String, seen: Seen
            var body: some View {
                Color.gray.background(GeometryReader { g in
                    let r = g.frame(in: .global)
                    Color.clear.onAppear { seen.frames[name] = r }.onChangeValue(of: r) { seen.frames[name] = $0 }
                })
            }
        }
        struct All: View {
            @ObservedObject var seen: Seen
            var body: some View {
                FloatStack {
                    if !seen.up { Part(name: "said", seen: seen).floats(.said) }
                    if seen.up { Part(name: "up", seen: seen).floats(.up) }
                    Part(name: "bottom", seen: seen).frame(height: 150).onAppear { seen.came += 1 }.floats(.bottom)
                }
                .ignoresSafeArea()
            }
        }
        let seen = Seen(), window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 700))
        window.rootViewController = UIHostingController(rootView: All(seen: seen))
        window.isHidden = false
        for _ in 0..<100 where seen.frames["bottom"] == nil { try? await Task.sleep(nanoseconds: 10_000_000) }
        seen.up = true
        for _ in 0..<100 where seen.frames["up"] == nil { try? await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(seen.frames["bottom"], CGRect(x: 0, y: 550, width: 390, height: 150))
        XCTAssertEqual(seen.frames["up"], CGRect(x: 0, y: 0, width: 390, height: 550))
        XCTAssertEqual(seen.came, 1)
        window.isHidden = true
    }
}
