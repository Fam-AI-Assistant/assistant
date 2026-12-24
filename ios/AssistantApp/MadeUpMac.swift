// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
#if DEBUG && targetEnvironment(simulator)
import Foundation

/// A Mac that's made up, for the screen tests (AssistantAppUITests). They run
/// outside the app, so they hand its answers over as it starts, by what's asked:
///
///   {"GET /me": {...}, "POST /say": {"frames": [{"heard": "..."}, ...]}}
///
/// The family map is all on one route, so its answers are by what's asked there: "POST /map look".
///
/// What isn't there is waited for (/feed and /screen), said yes to (a POST), or
/// isn't at the Mac. Only in a build for testing in the simulator, so there's
/// no trace of it in one that's put on a phone.
final class MadeUpMac: URLProtocol {
    private static var answers: [String: Any] = [:]

    /// What the app starts with. Nil: it starts as it always does.
    @MainActor
    static var asked: SettingsStore? {
        guard let said = ProcessInfo.processInfo.environment["MADE_UP_MAC"],
              let got = (try? JSONSerialization.jsonObject(with: Data(said.utf8))) as? [String: Any] else { return nil }
        answers = got
        let key = PhoneKey(point: Data(count: 65), saved: Data([7]), sign: { _ in Data([1]) })
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [MadeUpMac.self]
        let session = URLSession(configuration: c)
        var data = try? JSONEncoder().encode(Held(pairing: Pairing(host: "home-mac.made-up.ts.net", port: 443, key: key.saved, assistant: "Juniper")))
        let kept = SettingsStore.Kept(ready: { true }, read: { data.map(KeychainHelper.Found.item) ?? .nothing },
                                      write: { data = $0; return true }, delete: { data = nil; return true })
        return SettingsStore(kept: kept, client: { BridgeClient(host: $0.host, port: $0.port, key: key, session: session) })
    }

    /// iOS isn't asked for anything: its question would be over the screen.
    static let notices = Notices(mayAsk: { false }, ask: { false }, allowed: { true }, put: { _, _, _ in true }, take: { _ in }, there: { [] })
    static let ringer = Ringer(allowed: { true }, waiting: { [:] }, ring: { _, _ in true }, cancel: { _ in }, take: { _ in })

    /// It's in the middle of an ocean, and iOS isn't asked. A yes is taken without a face.
    @MainActor
    static func location(_ settings: SettingsStore) -> LocationSync {
        LocationSync(settings: settings, spot: Adrift(), store: .at(nil), reminder: SharingReminder { _ in }, prove: { _ in .yes })
    }

    @MainActor
    private final class Adrift: Whereabouts {
        var access = LocationAccess.notAsked
        let isPrecise = true
        var onFix: ((Fix) -> Void)?, onMove: (() -> Void)?, onLooked: (() -> Void)?, onAccess: (() -> Void)?
        func ask() { access = .always; onAccess?() }
        func watch(_: [WatchedPlace]) {}
        func look() { onFix?(Fix(at: Date(), lat: -30, lon: -120, acc: 20)); onLooked?() }
        func gps(_: Bool) {}
        func stop() {}
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    override func startLoading() {
        var what = "\(request.httpMethod ?? "GET") \(request.url?.path ?? "")"
        if what == "POST /map", let asked = body, let said = try? JSONDecoder().decode(MapAsk.self, from: asked) {
            what += " \(said.what)"
            if said.what == "end", said.who == nil { for all in ["how", "look"] { MadeUpMac.answers["POST /map \(all)"] = nil } }
            if MadeUpMac.answers[what] == nil { return give(200, Data(#"{"do": "\#(said.what == "how" ? "stop" : "go")"}"#.utf8)) }
        }
        guard let answer = MadeUpMac.answers[what] else {
            if what == "GET /feed" || what == "GET /screen" { return }
            return give(what.hasPrefix("POST") ? 200 : 404, Data(#"{"ok": true, "blocks": []}"#.utf8))
        }
        // As the Mac does: what the app has already isn't said again.
        if let mark = (answer as? [String: Any])?["mark"] as? String, request.url?.query?.contains("since=\(mark)") == true { return }
        if let frames = (answer as? [String: Any])?["frames"] as? [[String: Any]] {
            give(200, frames.map(MadeUpMac.frame).reduce(Data(), +))
        } else {
            give(200, (try? JSONSerialization.data(withJSONObject: answer)) ?? Data())
        }
    }

    private var body: Data? {
        guard let stream = request.httpBodyStream else { return request.httpBody }
        var all = Data(), some = [UInt8](repeating: 0, count: 4096)
        stream.open()
        while case let n = stream.read(&some, maxLength: some.count), n > 0 { all.append(contentsOf: some[..<n]) }
        stream.close()
        return all
    }

    private static func frame(_ said: [String: Any]) -> Data {
        let body = (try? JSONSerialization.data(withJSONObject: said)) ?? Data()
        var n = UInt32(body.count).bigEndian
        return Data("J".utf8) + withUnsafeBytes(of: &n) { Data($0) } + body
    }

    private func give(_ status: Int, _ data: Data) {
        guard let url = request.url, let head = HTTPURLResponse(url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: nil) else { return }
        client?.urlProtocol(self, didReceive: head, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }
}
#endif
