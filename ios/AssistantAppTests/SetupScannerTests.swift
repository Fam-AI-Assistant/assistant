// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import CryptoKit
import XCTest
@testable import AssistantApp

private let home = "home-mac.made-up.ts.net"

/// A key made here, not in the chip, so what comes of it is known.
private func testKey(_ n: UInt8 = 7) -> PhoneKey {
    let k = try! P256.Signing.PrivateKey(rawRepresentation: Data(repeating: n, count: 32))
    return PhoneKey(point: k.publicKey.x963Representation, saved: Data([n]), sign: { try k.signature(for: $0).derRepresentation })
}

/// The Mac, made up: each request gets the next answer.
private final class FakeMac: URLProtocol {
    static var answers: [(Int, String)] = []
    static var asked: [URLRequest] = []
    static var date: Date?
    static var down = false
    /// Happens while the first request is on its way.
    static var meanwhile: (() -> Void)?

    static func start(_ answers: [(Int, String)]) {
        (self.answers, asked, date, down, meanwhile) = (answers, [], nil, false, nil)
    }

    static func client(_ key: PhoneKey = testKey(), host: String = home, port: Int = 443) -> BridgeClient {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [FakeMac.self]
        return BridgeClient(host: host, port: port, key: key, session: URLSession(configuration: c))
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    override func startLoading() {
        FakeMac.asked.append(request)
        FakeMac.meanwhile?()
        FakeMac.meanwhile = nil
        guard !FakeMac.down, !FakeMac.answers.isEmpty else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        let (status, body) = FakeMac.answers.removeFirst()
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(secondsFromGMT: 0)
        f.dateFormat = "EEE, dd MMM yyyy HH:mm:ss 'GMT'"
        let head = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1",
                                   headerFields: ["Date": f.string(from: FakeMac.date ?? Date())])!
        client?.urlProtocol(self, didReceive: head, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

/// The Keychain, made up.
private final class FakeKept {
    var data: Data?
    var ready = true, cantTell = false, saves = true

    var kept: SettingsStore.Kept {
        SettingsStore.Kept(ready: { self.ready },
                           read: { self.cantTell ? .cantTell : self.data.map(KeychainHelper.Found.item) ?? .nothing },
                           write: { if self.saves { self.data = $0 }; return self.saves },
                           delete: { self.data = nil; return true })
    }
}

private let me = #"{"assistant": "Juniper", "person": "Sam Example", "name": "Sam's test phone", "menu": {"mail": true, "paid": false}}"#

final class PhoneKeyTests: XCTestCase {
    /// The same numbers, worked out by the Mac's own code: tests/test_basics.py reads them from here.
    static let id = "c8f193e678e762f9c4b2"
    static let digits = "7506"
    static let signedWords = "2091c156c5aa22697416e695541d31742564e45676f87e71d2472b4c5093d142"

    func testItSaysWhatTheMacExpects() {
        let key = testKey()
        XCTAssertEqual(key.point.count, 65)
        XCTAssertEqual(key.id, PhoneKeyTests.id)
        XCTAssertEqual(key.digits(code: "made-up-code"), PhoneKeyTests.digits)
        let words = PhoneKey.words(method: "POST", path: "/say?a=b%20c", body: Data(#"{"text": "hello"}"#.utf8), at: "1800000000",
                                   once: "AAAAAAAAAAAAAAAAAAAAAA")
        XCTAssertEqual(SHA256.hash(data: words).map { String(format: "%02x", $0) }.joined(), PhoneKeyTests.signedWords)
    }

    func testARequestIsSignedOverExactlyWhatGoesOut() throws {
        let key = testKey(), client = FakeMac.client(key, port: 8443), body = Data("{}".utf8)
        let sent = try client.request("POST", "/reply", query: [("id", "a b&c"), ("from", "3")], body: body)
        XCTAssertEqual(sent.url?.absoluteString, "https://\(home):8443/reply?id=a%20b%26c&from=3")
        let h = sent.allHTTPHeaderFields ?? [:], once = try XCTUnwrap(h["X-Phone-Once"])
        XCTAssertEqual(h["X-Phone"], key.id)
        XCTAssertNotNil(once.range(of: "^[A-Za-z0-9_-]{22}$", options: .regularExpression))
        let words = PhoneKey.words(method: "POST", path: "/reply?id=a%20b%26c&from=3", body: body, at: h["X-Phone-Time"]!, once: once)
        let signature = try P256.Signing.ECDSASignature(derRepresentation: Data(base64Encoded: h["X-Phone-Signature"]!)!)
        XCTAssertTrue(try P256.Signing.PublicKey(x963Representation: key.point).isValidSignature(signature, for: words))
        XCTAssertNotEqual(PhoneKey.once(), PhoneKey.once())
        XCTAssertEqual(try client.request("GET", "/me").url?.port, 8443)
        XCTAssertNil(try FakeMac.client().request("GET", "/me").url?.port)
    }

    func testAKeyInTheChipIsTheSameOneLater() throws {
        try XCTSkipUnless(SecureEnclave.isAvailable, "no security chip here")
        let made = try PhoneKey.make(), again = try PhoneKey(saved: made.saved), words = Data("words".utf8)
        XCTAssertEqual(made.point, again.point)
        let signature = try P256.Signing.ECDSASignature(derRepresentation: again.sign(words))
        XCTAssertTrue(try P256.Signing.PublicKey(x963Representation: made.point).isValidSignature(signature, for: words))
        XCTAssertNotEqual(made.id, try PhoneKey.make().id)
        XCTAssertThrowsError(try PhoneKey(saved: Data([1, 2, 3])))
    }
}

final class BridgeClientTests: XCTestCase {
    private func trouble(_ status: Int, times: Int = 1) async -> DoorError? {
        FakeMac.answers = Array(repeating: (status, "{}"), count: times)
        do { _ = try await FakeMac.client().me() } catch { return error as? DoorError }
        return nil
    }

    func testANotPairedIsAskedOnceMoreSignedAfresh() async throws {
        FakeMac.start([(401, "{}"), (200, me)])
        let got = try await FakeMac.client().me()
        XCTAssertEqual(got.assistant, "Juniper")
        let once = FakeMac.asked.map { $0.value(forHTTPHeaderField: "X-Phone-Once") }
        XCTAssertEqual(once.count, 2)
        XCTAssertNotEqual(once[0], once[1])
    }

    func testEachRefusalIsItsOwn() async {
        FakeMac.start([])
        var got = await trouble(401, times: 2)
        XCTAssertEqual(got, .notPaired)
        for (status, want) in [(403, DoorError.anotherLogin), (404, .notHere), (502, .noAnswer), (500, .went(wrong: 500)),
                               (200, .trouble)] {
            got = await trouble(status)
            XCTAssertEqual(got, want)
        }
        FakeMac.date = Date(timeIntervalSinceNow: -900)
        got = await trouble(401)
        XCTAssertEqual(got, .clock)
        XCTAssertEqual(FakeMac.answers.count, 0)
        FakeMac.down = true
        got = await trouble(200)
        XCTAssertEqual(got, .noAnswer)
    }

    func testItSaysWhatThisAppIs() async throws {
        FakeMac.start([(200, #"{"ok": true, "blocks": ["text"]}"#)])
        let blocks = try await FakeMac.client().opened(can: [])
        XCTAssertEqual(blocks, ["text"])
        XCTAssertNotNil(AppVersion.version.range(of: #"^\d{1,4}(\.\d{1,4}){0,3}$"#, options: .regularExpression))
        XCTAssertGreaterThan(AppVersion.build, 0)
    }
}

final class SetupCodeTests: XCTestCase {
    private func code(host: String = home, port: String = "443", code: String = "made-up-code-0123456789", kind: String = "1") -> String {
        #"{"assistant":\#(kind),"host":"\#(host)","port":\#(port),"code":"\#(code)"}"#
    }

    func testTheMacsCode() {
        XCTAssertEqual(SetupCode.read(code()), .code(SetupCode(host: home, port: 443, code: "made-up-code-0123456789")))
    }

    func testOneFromLaterSaysSo() {
        XCTAssertEqual(SetupCode.read(code(kind: "2")), .newer)
        XCTAssertEqual(SetupCode.read(#"{"assistant":3,"somewhere":"else"}"#), .newer)
    }

    func testAnythingElseIsntOurs() {
        for text in ["", "https://example.com", "{}", "[]", code(kind: "true"), code(kind: "0"), code(host: "example.com"),
                     code(host: "example.com/" + home), code(host: home + ".example.com"), code(host: home + ":1"),
                     code(host: home.uppercased()), code(host: "a@" + home), code(host: ".ts.net"),
                     code(host: "made-up.ts.net"), code(host: home + "\\n"), code(port: "0"), code(port: "65536"),
                     code(port: "\"443\""), code(code: "short"), code(code: "has a space in it"), code(code: "made-up-code-012345\\n"),
                     code() + String(repeating: " ", count: 2000)] {
            XCTAssertEqual(SetupCode.read(text), .notOurs, text)
        }
    }
}

@MainActor
final class SetupPairingTests: XCTestCase {
    private let kept = FakeKept()
    private var made = 0
    private var clock = Date()
    private let scan = #"{"assistant":1,"host":"\#(home)","port":8443,"code":"made-up-code-0123456789"}"#
    private lazy var settings = SettingsStore(kept: kept.kept, client: { FakeMac.client(host: $0.host, port: $0.port) })
    private var seen: [SetupPairing.Step] = []

    override func setUp() async throws { FakeMac.start([]) }

    private func pairing() -> SetupPairing {
        let p = SetupPairing(settings: settings, make: { self.made += 1; return testKey() }, open: { testKey($0[0]) },
                             client: { FakeMac.client($1, host: $0.host, port: $0.port) },
                             sleep: {
                                 self.clock += 1.5
                                 self.seen.append(self.now!.step)
                                 self.pausing()
                                 try Task.checkCancellation()
                             }, now: { self.clock })
        now = p
        return p
    }
    private var now: SetupPairing?
    private var pausing: () -> Void = {}

    private func go(_ answers: [(Int, String)], _ text: String? = nil) async -> SetupPairing.Step {
        FakeMac.start(answers)
        let p = pairing()
        p.scanned(text ?? scan, name: "Sam's test phone")
        p.yes()
        await p.asking?.value
        return p.step
    }

    private func state(_ s: String) -> (Int, String) { (200, #"{"state": "\#(s)"}"#) }
    private let yes = (200, #"{"state": "in", "assistant": "Juniper"}"#)
    private let over = SetupPairing.Step.problem(SetupPairing.ended)

    private func held() -> Held? { kept.data.flatMap { try? JSONDecoder().decode(Held.self, from: $0) } }

    func testFromTheCodeToTheYes() async {
        let step = await go([state("waiting"), state("waiting"), yes])
        XCTAssertEqual(step, .done)
        let digits = testKey().digits(code: "made-up-code-0123456789")
        XCTAssertEqual(seen, Array(repeating: .asking(digits: digits, note: nil), count: 2))
        XCTAssertEqual(settings.pairing, Pairing(host: home, port: 8443, key: Data([7]), assistant: "Juniper"))
        XCTAssertEqual(SettingsStore(kept: kept.kept).pairing, settings.pairing)       // there the next time it opens
        XCTAssertEqual(settings.assistant, "Juniper")
        XCTAssertEqual(FakeMac.asked.map { $0.url?.path }, ["/pair", "/pair", "/pair"])
    }

    func testNothingIsSentUntilItsTheirMac() async {
        FakeMac.start([yes])
        let p = pairing()
        p.scanned(scan, name: "")
        XCTAssertEqual(p.step, .check(mac: home))
        p.scanned(scan.replacingOccurrences(of: "home-mac", with: "another-mac"), name: "")      // the camera saw two
        XCTAssertEqual(p.step, .check(mac: home))
        p.again()
        XCTAssertNil(p.asking)
        XCTAssertEqual(FakeMac.asked.count, 0)
        XCTAssertNil(kept.data)
        p.yes()                               // to nothing
        XCTAssertNil(p.asking)
    }

    func testNothingIsLeftAfterANo() async {
        for (answer, words) in [("no", "said no"), ("closed", "isn't good any more"), ("another phone", "Another phone")] {
            guard case .problem(let why) = await go([state("waiting"), state(answer), (401, "{}")]) else { return XCTFail(answer) }
            XCTAssertTrue(why.contains(words), why)
            XCTAssertNil(settings.pairing)
            XCTAssertEqual(held()?.asked?.heard, false)
        }
        XCTAssertEqual(made, 1)               // the next try has the same key, in case
    }

    func testAYesThatGotLostIsFoundOut() async {
        let step = await go([state("waiting"), (401, "{}"), (200, me)])
        XCTAssertEqual(step, .done)
        XCTAssertEqual(settings.assistant, "Juniper")
    }

    func testAMacThatHasStoppedAddingIsntAskedAgainAndAgain() async {
        var step = await go([(401, "{}"), (401, "{}"), (401, "{}")])    // each try nobody's waiting for counts against the door
        XCTAssertEqual(step, over)
        XCTAssertEqual(FakeMac.asked.count, 2)
        step = await go([state("waiting"), (401, "{}"), (401, "{}"), (401, "{}"), (401, "{}"), (401, "{}")])
        XCTAssertEqual(step, over)
        XCTAssertEqual(FakeMac.asked.map { $0.url?.path }, ["/pair", "/pair", "/me", "/pair"])
        XCTAssertNil(settings.pairing)
    }

    func testOneThatIosSentTwiceIsAskedAgain() async {
        let step = await go([(401, "{}"), state("waiting"), yes])
        XCTAssertEqual(step, .done)
    }

    // MARK: closed halfway

    func testClosedHalfwayItGoesOnWithTheSameKey() async {
        FakeMac.start([state("waiting")])
        var p = pairing()
        pausing = { p.close() }
        p.scanned(scan, name: "Sam's test phone")
        p.yes()
        await p.asking?.value
        XCTAssertEqual(p.step, .scanning)
        XCTAssertNil(settings.pairing)
        XCTAssertEqual(held()?.asked?.heard, true)
        pausing = {}
        // The yes came at the Mac meanwhile, and its window is shut. The app has been closed too.
        settings = SettingsStore(kept: kept.kept, client: { FakeMac.client(host: $0.host, port: $0.port) })
        FakeMac.start([(401, "{}"), (200, me)])
        p = pairing()
        p.resume()
        await p.asking?.value
        XCTAssertEqual(p.step, .done)
        XCTAssertEqual(made, 1)
        XCTAssertEqual(held(), Held(pairing: Pairing(host: home, port: 8443, key: Data([7]), assistant: "Juniper")))
        p = pairing()
        p.resume()                            // nothing to go on with
        XCTAssertEqual(p.step, .scanning)
    }

    func testTheSameMacGetsTheSameKeyWhateverTheCode() async {
        var step = await go([state("waiting"), (403, "{}")])
        XCTAssertEqual(step, .problem(DoorError.anotherLogin.words))
        step = await go([yes])
        XCTAssertEqual(step, .done)
        XCTAssertEqual(made, 1)
        settings.forget()
        _ = await go([(403, "{}")])
        step = await go([yes], scan.replacingOccurrences(of: "made-up-code", with: "a-newer-code"))
        XCTAssertEqual(step, .done)
        XCTAssertEqual(made, 2)
    }

    func testOneThatsInIsntToldNo() async {
        // Closed halfway, said yes to, and by now the Mac has another code up.
        for answer in ["no", "closed"] {
            let step = await go([state("waiting"), state(answer), (200, me)])
            XCTAssertEqual(step, .done, answer)
            XCTAssertEqual(settings.assistant, "Juniper")
            settings.forget()
        }
    }

    func testStartingOverDropsTheOldTry() async {
        FakeMac.start([state("waiting"), yes])
        let p = pairing()
        pausing = { p.startOver() }
        p.scanned(scan, name: "")
        p.yes()
        await p.asking?.value
        XCTAssertEqual(p.step, .scanning)
        XCTAssertNil(settings.pairing)
        XCTAssertEqual(held()?.asked?.heard, false)
        XCTAssertEqual(FakeMac.asked.count, 1)
    }

    func testABadConnectionIsWaitedOutForTenMinutes() async {
        var step = await go([(502, ""), state("waiting"), (500, ""), yes])
        XCTAssertEqual(step, .done)
        XCTAssertEqual(seen.first, .asking(digits: nil, note: DoorError.noAnswer.words))
        settings.forget()
        FakeMac.start([])
        let from = clock
        step = await go([])
        XCTAssertEqual(step, over)
        XCTAssertEqual(clock.timeIntervalSince(from), SetupPairing.most, accuracy: 5)
        // It had heard, so it may be in: that isn't called a bad code.
        FakeMac.start([state("waiting")])
        let p = pairing()
        p.scanned(scan, name: "")
        p.yes()
        await p.asking?.value
        XCTAssertEqual(p.step, .problem(DoorError.noAnswer.words))
        XCTAssertEqual(held()?.asked?.heard, true)
        step = await go([(403, "{}")])        // waiting doesn't help this one
        XCTAssertEqual(step, .problem(DoorError.anotherLogin.words))
    }

    func testTheSameMacAgainKeepsTheKeyAndAnotherMacIsRefused() async {
        _ = await go([yes])
        var step = await go([yes])
        XCTAssertEqual(step, .done)
        XCTAssertEqual(made, 1)
        let other = scan.replacingOccurrences(of: "home-mac", with: "another-mac")
        step = await go([yes], other)
        guard case .problem(let why) = step else { return XCTFail() }
        XCTAssertTrue(why.contains("another Mac"))
        XCTAssertEqual(FakeMac.asked.count, 0)
        XCTAssertEqual(settings.pairing?.host, home)
        settings.forget()
        step = await go([yes], other)
        XCTAssertEqual(step, .done)
        XCTAssertEqual(made, 2)
    }

    func testWhatIsntACodeAsksNobody() async {
        let step = await go([yes], "https://example.com")
        guard case .problem = step else { return XCTFail() }
        XCTAssertEqual(FakeMac.asked.count, 0)
        XCTAssertEqual(made, 0)
    }

    func testAKeyThatCantBeSavedIsSaid() async {
        kept.saves = false
        guard case .problem(var why) = await go([yes]) else { return XCTFail() }
        XCTAssertTrue(why.contains("nothing was sent"))
        XCTAssertEqual(FakeMac.asked.count, 0)
        (kept.saves, made) = (true, 0)
        FakeMac.start([state("waiting"), yes, yes])
        let p = pairing()
        pausing = { self.kept.saves = false }
        p.scanned(scan, name: "")
        p.yes()
        await p.asking?.value
        guard case .problem(let later) = p.step else { return XCTFail() }
        why = later
        XCTAssertTrue(why.contains("couldn't save that"))
        XCTAssertNil(settings.pairing)
        (kept.saves, pausing) = (true, {})
        let again = pairing()
        again.resume()                        // as it says to
        await again.asking?.value
        XCTAssertEqual(again.step, .done)
        XCTAssertEqual(made, 1)
    }

    // MARK: how it stands, and taking it off

    func testBeforeTheFirstUnlockItNeverSaysNotPaired() async throws {
        kept.data = try JSONEncoder().encode(Held(pairing: Pairing(host: home, port: 443, key: Data([7]), assistant: "Juniper")))
        kept.ready = false
        let s = SettingsStore(kept: kept.kept, client: { FakeMac.client(host: $0.host) })
        XCTAssertTrue(s.waiting)
        kept.ready = true
        kept.cantTell = true
        s.load()
        XCTAssertTrue(s.waiting)
        XCTAssertNil(s.pairing)
        kept.cantTell = false
        FakeMac.start([(200, me), (200, #"{"ok": true, "blocks": []}"#)])
        await s.look()
        XCTAssertFalse(s.waiting)
        XCTAssertEqual(s.me?.person, "Sam Example")
        XCTAssertEqual(FakeMac.asked.map { $0.url?.path }, ["/me", "/app"])
    }

    func testBeingToldNotPairedTakesNothingAway() async {
        _ = await go([yes])
        FakeMac.start([(401, "{}"), (401, "{}")])
        await settings.look()
        XCTAssertEqual(settings.trouble, .notPaired)
        XCTAssertNotNil(settings.pairing)
        // The door counts each of those, so it isn't asked every time the app opens.
        for s in [settings, SettingsStore(kept: kept.kept, client: { FakeMac.client(host: $0.host) }, now: { Date(timeIntervalSinceNow: 80_000) })] {
            FakeMac.start([])
            await s.look()
            XCTAssertEqual(s.trouble, .notPaired)
            XCTAssertEqual(FakeMac.asked.count, 0)
        }
        let later = SettingsStore(kept: kept.kept, client: { FakeMac.client(host: $0.host) }, now: { Date(timeIntervalSinceNow: 90_000) })
        FakeMac.start([(401, "{}")])
        await later.look()
        XCTAssertEqual(FakeMac.asked.count, 1)
        FakeMac.start([(200, me.replacingOccurrences(of: "Juniper", with: "Rowan")), (404, "{}")])
        await settings.look(byHand: true)
        XCTAssertNil(settings.trouble)
        XCTAssertEqual(settings.assistant, "Rowan")            // renamed at the Mac
        XCTAssertEqual(SettingsStore(kept: kept.kept).assistant, "Rowan")
        XCTAssertNil(held()?.refused)
    }

    func testAnAnswerFromBeforeChangesNothing() async {
        _ = await go([yes])
        for answer in [(401, "{}"), (200, me.replacingOccurrences(of: "Juniper", with: "Rowan"))] {
            FakeMac.start([answer, answer])
            FakeMac.meanwhile = { DispatchQueue.main.sync { XCTAssertTrue(self.settings.save(self.settings.pairing!)) } }
            await settings.look()
            XCTAssertNil(settings.trouble)
            XCTAssertNil(settings.me)
            XCTAssertFalse(settings.asking)
            XCTAssertEqual(settings.assistant, "Juniper")
            XCTAssertNil(held()?.refused)
        }
    }

    func testTakingItOff() async {
        _ = await go([yes])
        FakeMac.start([])
        var why = await settings.leave()
        XCTAssertEqual(why, .noAnswer)
        XCTAssertNotNil(settings.pairing)     // the Mac hasn't heard, so it's the owner's to say
        FakeMac.start([(200, #"{"ok": true}"#)])
        why = await settings.leave()
        XCTAssertNil(why)
        XCTAssertNil(kept.data)
        _ = await go([yes])
        FakeMac.start([(401, "{}"), (401, "{}")])
        why = await settings.leave()          // taken off at the Mac already
        XCTAssertNil(why)
        XCTAssertNil(settings.pairing)
        _ = await go([yes])
        let stuck = SettingsStore(kept: kept.kept, client: { _ in nil })       // the chip won't open its key
        why = await stuck.leave()
        XCTAssertEqual(why, .trouble)
        XCTAssertNotNil(stuck.pairing)
    }

    func testTheMenuShowsWhatTheMacSays() {
        XCTAssertEqual(SettingsView.menu(["paid": false, "mail": true, "something new": true]).map(\.name), ["Mail", "Spending"])
    }
}
