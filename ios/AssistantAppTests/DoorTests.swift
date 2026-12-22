// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// Does what Tailscale does between the phone and the door: takes the request
/// in for the Mac's name, says who's signed in, and hands it on inside the Mac.
private final class ThroughTailscale: URLProtocol {
    static var port = 0

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    override func startLoading() {
        var to = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)!
        let host = to.host!
        (to.scheme, to.host, to.port) = ("http", "127.0.0.1", ThroughTailscale.port)
        var on = URLRequest(url: to.url!)
        on.httpMethod = request.httpMethod
        on.allHTTPHeaderFields = request.allHTTPHeaderFields
        for (k, v) in ["Host": host, "Tailscale-User-Login": "sam@example.com", "X-Forwarded-For": "192.0.2.10",
                       "X-Forwarded-Proto": "https"] { on.setValue(v, forHTTPHeaderField: k) }
        if let body = request.httpBodyStream {
            var all = Data(), some = [UInt8](repeating: 0, count: 4096)
            body.open()
            while case let n = body.read(&some, maxLength: some.count), n > 0 { all.append(contentsOf: some[..<n]) }
            body.close()
            on.httpBody = all
        }
        URLSession(configuration: .ephemeral).dataTask(with: on) { data, answer, error in
            guard let data, let answer else {
                self.client?.urlProtocol(self, didFailWithError: error ?? URLError(.unknown))
                return
            }
            self.client?.urlProtocol(self, didReceive: answer, cacheStoragePolicy: .notAllowed)
            self.client?.urlProtocol(self, didLoad: data)
            self.client?.urlProtocolDidFinishLoading(self)
        }.resume()
    }
}

/// Against the door as it really is. tests/app_door.py starts one and says how
/// to run this; skipped without it.
@MainActor
final class DoorTests: XCTestCase {
    func testFromTheScanToTakingItOff() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let port = env["DOOR"].flatMap(Int.init), let scan = env["SCAN"] else { throw XCTSkip("no door: see tests/app_door.py") }
        guard case .code(let code) = SetupCode.read(scan) else { return XCTFail("the app can't read the Mac's code") }
        ThroughTailscale.port = port
        let through = URLSessionConfiguration.ephemeral
        through.protocolClasses = [ThroughTailscale.self]
        let session = URLSession(configuration: through)
        func client(_ p: Pairing) -> BridgeClient? {
            (try? PhoneKey(saved: p.key)).map { BridgeClient(host: p.host, port: p.port, key: $0, session: session) }
        }

        var data: Data?
        let settings = SettingsStore(kept: .init(ready: { true }, read: { data.map(KeychainHelper.Found.item) ?? .nothing },
                                                 write: { data = $0; return true }, delete: { data = nil; return true }),
                                     client: client)
        let key = try PhoneKey.make(), digits = key.digits(code: code.code)
        let pairing = SetupPairing(settings: settings, make: { key },
                                   client: { BridgeClient(host: $0.host, port: $0.port, key: $1, session: session) })
        // Named after its own digits: the yes only comes if the Mac's are the same.
        pairing.scanned(scan, name: digits)
        XCTAssertEqual(pairing.step, .check(mac: code.host))
        pairing.yes()
        await pairing.asking?.value
        XCTAssertEqual(pairing.step, .done)
        XCTAssertEqual(settings.assistant, "Juniper")

        await settings.look()
        XCTAssertNil(settings.trouble)
        let me = try XCTUnwrap(settings.me), there = try XCTUnwrap(settings.makeClient())
        XCTAssertEqual(me.name, digits)
        XCTAssertEqual(Set(me.menu.keys), Set(SettingsView.menu.map(\.item)))
        let blocks = try await there.opened(can: [])
        XCTAssertFalse(blocks.isEmpty)

        var slow = there
        slow.now = { Date(timeIntervalSinceNow: -900) }
        do {
            _ = try await slow.me()
            XCTFail("an old signature got in")
        } catch { XCTAssertEqual(error as? DoorError, .clock) }

        let why = await settings.leave()
        XCTAssertNil(why)
        XCTAssertNil(data)
        do {
            _ = try await there.me()
            XCTFail("it's off, and still got in")
        } catch { XCTAssertEqual(error as? DoorError, .notPaired) }
    }
}
