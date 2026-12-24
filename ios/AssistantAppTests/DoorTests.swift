// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import XCTest
@testable import AssistantApp

/// Does what Tailscale does between the phone and the door: takes the request
/// in for the Mac's name, says who's signed in, and hands it on inside the Mac.
/// The answer comes back as it's made, as Tailscale's does.
private final class ThroughTailscale: URLProtocol, URLSessionDataDelegate {
    static var port = 0
    /// The phone loses its signal once this much of an answer to this has come.
    static var cut: (path: String, after: Int)?
    static var cuts = 0

    private var inside: URLSession?
    private var had = 0

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() { inside?.invalidateAndCancel() }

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
        inside = URLSession(configuration: .ephemeral, delegate: self, delegateQueue: nil)
        inside?.dataTask(with: on).resume()
    }

    func urlSession(_: URLSession, dataTask _: URLSessionDataTask, didReceive answer: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        client?.urlProtocol(self, didReceive: answer, cacheStoragePolicy: .notAllowed)
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask _: URLSessionDataTask, didReceive data: Data) {
        client?.urlProtocol(self, didLoad: data)
        had += data.count
        guard let cut = ThroughTailscale.cut, request.url?.path == cut.path, had >= cut.after else { return }
        (ThroughTailscale.cut, ThroughTailscale.cuts) = (nil, ThroughTailscale.cuts + 1)
        client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost))
        inside = nil
        session.invalidateAndCancel()
    }

    func urlSession(_ session: URLSession, task _: URLSessionTask, didCompleteWithError error: Error?) {
        guard inside != nil else { return }
        if let error { client?.urlProtocol(self, didFailWithError: error) } else { client?.urlProtocolDidFinishLoading(self) }
        session.finishTasksAndInvalidate()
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
        let blocks = try await there.opened(can: Surface.can)
        XCTAssertFalse(blocks.isEmpty)

        try await talk(settings)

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

    /// Everything in the conversation, with the Mac's real answers to it.
    private func talk(_ settings: SettingsStore) async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        UserDefaults().removePersistentDomain(forName: "door-tests")
        let mic = MadeUpMic(), player = AudioPlayer()
        (player.take, player.letGo, player.make) = ({}, {}, { _ in QuietSound() })
        let talk = Conversation(settings: settings, player: player, microphone: mic, voice: MadeUpVoice(),
                                store: PendingStore(file: nil), kept: KeptSpeech(folder: folder),
                                saved: UserDefaults(suiteName: "door-tests")!, inEars: { false })
        func until(_ what: String, _ yes: () -> Bool, line: UInt = #line) async {
            for _ in 0..<1500 where !yes() { try? await Task.sleep(nanoseconds: 10_000_000) }
            XCTAssertTrue(yes(), "never happened: \(what), \(talk.turns), \(String(describing: settings.trouble))", line: line)
        }
        func said() -> [String] { talk.rows.map(\.entry.text) }
        func over(_ what: String, line: UInt = #line) async { await until(what, { talk.turns.isEmpty }, line: line) }
        let inbox = Inbox(settings: settings), phone = MadeUpNotices()
        let push = PushManager(settings: settings, inbox: inbox, notices: phone.notices, register: {})
        talk.news = { inbox.took($0) }
        talk.cameBack()

        talk.draft = "what's it like out"
        talk.send()
        await over("a typed message is answered")
        XCTAssertEqual(said(), ["what's it like out", "You asked: what's it like out."])

        talk.openMic()
        await until("the microphone opens") { talk.mic == .open }
        talk.closeMic()                                                     // 64,000 bytes of it
        let spoken = talk.newest
        await until("it's heard") { player.message == spoken }
        await over("what was said is answered")
        XCTAssertEqual(said().suffix(2), ["what's the weather", "You asked: what's the weather."])
        XCTAssertEqual(player.clip(spoken).pcm.count, 24_000)
        XCTAssertTrue(player.has(spoken))

        ThroughTailscale.cut = ("/say", 60)                                  // the signal goes in the middle
        talk.draft = "a long one"
        talk.send()
        let long = "This is part 1. This is part 2. This is part 3. This is part 4. This is part 5. This is part 6."
        await until("it's all there") { talk.turns.last?.pieces.filter { !$0.mine }.map(\.words).joined(separator: " ") == long
            || said().last == long }
        XCTAssertEqual(ThroughTailscale.cuts, 1)
        await over("it's over")
        XCTAssertEqual(said().filter { $0 == "a long one" }.count, 1)

        for spokenAnswer in [false, true] {
            talk.draft = "the lamp, please"
            talk.send()
            await until("it asks") { talk.asking?.question.text == "Can I turn on the porch lamp?" }
            if spokenAnswer {
                mic.clip = Clip(pcm: Data(count: 32_000), spoken: 0.5)
                talk.openMic()
                await until("the microphone opens") { talk.mic == .open }
                talk.closeMic()
            } else {
                let got = await talk.answer("No")
                XCTAssertTrue(got)
            }
            await over("the question is settled")
            XCTAssertNil(talk.asking)
            XCTAssertEqual(said().suffix(2), spokenAnswer ? ["yes", "You said yes."] : ["No", "You said No."])
        }

        talk.draft = "another long one"
        talk.send()
        await until("it has begun") { talk.turns.last?.pieces.count ?? 0 > 1 }
        talk.stop()
        await over("it's stopped")
        XCTAssertTrue(said().last?.hasSuffix(ConversationThread.cutOff) == true, said().last ?? "")

        talk.draft = "mute yourself"
        talk.send()
        await over("it's muted")
        XCTAssertFalse(talk.wantsSound)
        talk.toggleSound()
        await over("it's back")
        XCTAssertTrue(talk.wantsSound)
        XCTAssertEqual(said().last, "I'm back.")
        XCTAssertNil(talk.note)

        await until("what came is shown") { phone.up.count == 2 }
        XCTAssertEqual(Set(phone.up.map(\.title)), ["The porch door", "Another phone tried"])
        try await screens(settings, talk, inbox) { await until($0, $1, line: $2) }
        XCTAssertTrue(phone.up.isEmpty)                                      // they've been read
        let siri = await SiriAsk(settings: settings, talk: talk, push: push).ask("how far is the moon")
        XCTAssertEqual(siri, .answer("You asked: how far is the moon."))
        XCTAssertEqual(said().suffix(2), ["how far is the moon", "You asked: how far is the moon."])
        try await handsFree(settings, talk) { await until($0, $1, line: $2) }
        try await map(settings, talk) { await until($0, $1, line: $2) }
        talk.wentAway()
    }

    /// What's said to the phone with nobody touching it, locked and not.
    private func handsFree(_ settings: SettingsStore, _ talk: Conversation, _ until: (String, () -> Bool, UInt) async -> Void) async throws {
        await settings.look()                                               // it was picked from the menu meanwhile
        XCTAssertEqual(settings.me?.hands_free?.follow_up_s, 60)
        let there = try XCTUnwrap(settings.makeClient())
        var stops: [String] = [], unlocks = 0, ends: [Bool] = []
        talk.handsFree = { stops.append($0) }
        talk.needsUnlock = { unlocks += 1 }
        talk.ended = { _, words, how in ends.append(words && how == .ended(.answered)) }
        func say(_ bytes: Int, _ source: Overheard.Source = .wake, locked: Bool, line: UInt = #line) async {
            let before = ends.count
            XCTAssertNotNil(talk.say(Clip(pcm: Data(count: bytes), spoken: 1), .init(source: source, locked: locked, at: Date())), line: line)
            await until("it's over", { ends.count > before && !talk.isOn }, line)
        }
        let rows = talk.rows.count
        await say(64_000, locked: true)                                     // no conversation: a plain answer, and nothing of it here
        await say(64_000, .follow, locked: true)
        XCTAssertEqual(ends, [false, false])
        XCTAssertEqual(talk.rows.count, rows)
        XCTAssertTrue(talk.turns.isEmpty)
        await say(36_000, locked: true)
        XCTAssertEqual(unlocks, 1)
        let waits = try await there.held()
        XCTAssertEqual(waits, "send it to Alex")
        _ = try await there.held(forget: true)
        let gone = try await there.held()
        XCTAssertEqual(gone, "")

        let id = Conversation.newId(), first = try await there.handsFree(on: id, at: Date()), again = try await there.handsFree(on: id, at: Date())
        XCTAssertTrue(first.ok && first.left_s > 500 && again.left_s > 500, "\(first) \(again)")
        await say(64_000, locked: true)
        XCTAssertEqual(ends.last, true)
        await until("it's in the conversation", { talk.rows.last?.entry.text == "You asked: what's the weather." }, #line)
        await say(40_000, locked: true)
        XCTAssertEqual(stops, ["off"])
        try await there.woke([.init(at: Date().timeIntervalSince1970, what: .nearly, sure: 0.7, check: "other", locked: true)])
        try await there.handsFreeOff()
    }

    /// The family map: their own yes, a spot in the middle of an ocean, a place, and stopping, by the button and by saying so.
    private func map(_ settings: SettingsStore, _ talk: Conversation, _ until: (String, () -> Bool, UInt) async -> Void) async throws {
        let spot = Adrift(), chip = Chip(), there = try XCTUnwrap(settings.makeClient())
        var kept = SharingKept(), rings: [Date?] = [], heard = 0
        let location = LocationSync(settings: settings, spot: spot, chip: chip, store: .init(read: { .kept(kept) }, write: { kept = $0 }),
                                    reminder: SharingReminder { rings.append($0) }, prove: { _ in .yes },
                                    power: { PhonePower(battery: 64) })
        spot.access = .always
        await location.cameBack()
        let how = try XCTUnwrap(location.how, "\(String(describing: settings.trouble))")
        XCTAssertTrue(how.card.drives)
        XCTAssertTrue(how.ask && !how.shares && !how.looks && how.filevault == true)
        XCTAssertEqual(location.sheet, .card)
        do {
            _ = try await there.familyMap()
            XCTFail("it's shown before a yes")
        } catch { XCTAssertEqual(error as? DoorError, .notHere) }

        func share(line: UInt = #line) async throws -> MapPage.Dot? {
            try await Task.sleep(nanoseconds: 1_100_000_000)                // a yes in the same second as a stop is older than it
            let took = await location.agree(Set(how.card.names.map(\.id)))
            XCTAssertTrue(took, location.note ?? "", line: line)
            XCTAssertTrue(location.how?.shares == true && location.how?.looks == true, line: line)
            try await Task.sleep(nanoseconds: 1_100_000_000)
            spot.onFix?(Fix(at: Date(), lat: -30.5, lon: -120.25, acc: 20))
            await until("the Mac has it", { kept.points.isEmpty && kept.last > 0 }, line)
            return try await there.familyMap().people.first { $0.me }?.dot
        }
        let dot = try await share()
        XCTAssertEqual([dot?.lat, dot?.lon], [-30.5, -120.25])
        XCTAssertEqual(try XCTUnwrap(rings.last ?? nil).timeIntervalSinceNow, 86_400, accuracy: 60)      // the first reminder is the day after
        let took: MapNothing? = await location.change(MapAsk(what: "add_place", name: "The raft", lat: -30.5, lon: -120.25, radius: 150))
        XCTAssertNotNil(took)
        spot.onFix?(Fix(at: Date(), lat: -30.5, lon: -120.25, acc: 20))
        await until("it's watched", { spot.watched.count == 1 }, #line)
        let page = try await there.familyMap()
        XCTAssertEqual(page.people.first { $0.me }?.dot?.place, "The raft")
        XCTAssertEqual(page.places.map(\.name), ["The raft"])
        let alerts: MapAlerts? = await location.change(MapAsk(what: "alerts"))
        XCTAssertEqual(alerts?.news, [])

        chip.says = .car
        spot.onMove?()
        await until("GPS is on", { location.driving }, #line)
        spot.onFix?(Fix(at: Date(), lat: -30.6, lon: -120.25, acc: 5, speed: 20))
        await until("the Mac has it", { location.kept.points.isEmpty }, #line)
        let going = try await there.familyMap().people.first { $0.me }?.dot
        XCTAssertEqual([going?.lat, going?.speed], [-30.6, 20])
        XCTAssertEqual(going?.isDriving, true)
        let drives: MapDrives? = await location.tell(MapAsk(what: "drives", who: page.people.first { $0.me }?.id))
        XCTAssertEqual(drives?.drives, [])                                  // it isn't over
        let one: OneDrive? = await location.tell(MapAsk(what: "drive", who: page.people.first { $0.me }?.id, drive: "1798000000"))
        XCTAssertNotNil(one)
        XCTAssertNil(one?.drive)
        location.stop()
        XCTAssertFalse(location.driving)
        XCTAssertEqual(spot.did.last, "stop")
        await until("the Mac hears", { kept.owes.isEmpty }, #line)
        await location.refresh()
        XCTAssertEqual(location.how?.shares, false)

        _ = try await share()
        talk.wasPrivate = { heard += 1 }
        talk.draft = "stop sharing my location"
        talk.send()
        await until("it's done", { heard == 1 }, #line)
        XCTAssertTrue(talk.turns.last?.isPrivate == true)
        await location.refresh()
        XCTAssertEqual(location.how?.shares, false)
        XCTAssertFalse(kept.on)
        XCTAssertEqual(spot.did.last, "stop")
        XCTAssertNil(settings.trouble)
    }

    /// A photo they show it, a document the assistant puts up, the app's own
    /// screens, pictures, the browser with the assistant's hand on it, and what came.
    private func screens(_ settings: SettingsStore, _ talk: Conversation, _ inbox: Inbox,
                         _ until: (String, () -> Bool, UInt) async -> Void) async throws {
        let surface = Surface(settings: settings, inbox: inbox, load: { MadeUpSite.load($0, $1) })
        (MadeUpSite.pages, MadeUpSite.loaded) = (["https://example.com/": MadeUpSite.shop], [])
        let watch = surface.$layers.receive(on: DispatchQueue.main).sink { layers in       // no view here: it's there once it's up
            MainActor.assumeIsolated { if let mark = layers.last?.mark { surface.drew(mark) } }
        }
        defer {
            surface.wentAway()
            watch.cancel()
        }
        let paper = UIGraphicsImageRenderer(size: CGSize(width: 60, height: 40)).image { $0.fill(CGRect(x: 0, y: 0, width: 60, height: 40)) }
        let photo = try XCTUnwrap(ShowMePhoto.jpeg(paper))
        talk.show(photo, "what's this")
        await until("the photo is answered", { talk.turns.isEmpty }, #line)
        XCTAssertEqual(talk.rows.suffix(2).map(\.entry.text), ["what's this", "I see a image/jpeg of \(photo.count) bytes."])

        surface.cameBack()
        talk.draft = "the list, please"
        talk.send()
        await until("it says where that got to", { talk.turns.isEmpty }, #line)
        XCTAssertEqual(talk.rows.last?.entry.text, "sent to their phone. The document: up on their phone.")
        guard case .document(let page)? = surface.top else { return XCTFail("nothing's up") }
        XCTAssertEqual(page.title, "Camping")
        XCTAssertEqual(page.blocks.count, 3)
        XCTAssertTrue(page.isWhole)

        surface.openDocuments()
        await until("the list of them", { surface.top?.what == "documents" }, #line)
        guard case .documents(let saved)? = surface.top else { return XCTFail("no list") }
        XCTAssertEqual(saved.map(\.title), ["Camping"])
        XCTAssertEqual(saved.map(\.up), [true])
        XCTAssertEqual(surface.panels, SurfacePanel.allCases)
        for panel in surface.panels {
            surface.open(panel)
            await until("the \(panel.name)", { surface.top?.what == panel.rawValue || surface.note != nil }, #line)
            XCTAssertNil(surface.note)
        }
        while surface.top != nil { surface.putAway() }
        let there = try XCTUnwrap(settings.makeClient())
        for _ in 0..<200 {
            if case .nothing = try await there.document() { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        guard case .nothing = try await there.document() else { return XCTFail("the Mac thinks it's still up") }

        func say(_ words: String, line: UInt = #line) async -> String {
            talk.draft = words
            talk.send()
            await until("it's answered: \(words)", { talk.turns.isEmpty }, line)
            return talk.rows.last?.entry.text ?? ""
        }
        let kettles = await say("some kettles, please")
        XCTAssertEqual(kettles, "They're up on their phone.")
        guard case .pictures(let set)? = surface.top else { return XCTFail("no pictures") }
        XCTAssertEqual(set.shown.map(\.title), ["A red kettle", "Another"])
        let sharp = await surface.sharp(set.shown[0].id)
        XCTAssertNotNil(sharp)
        surface.putAway()
        for _ in 0..<200 {
            if try await there.pictures() == nil { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        let left = try await there.pictures()
        XCTAssertNil(left)

        try await Task.sleep(nanoseconds: 500_000_000)
        let same = try await there.home(have: surface.glance?.mark)
        XCTAssertNil(same, "the first screen isn't what the Mac has now")

        let opened = await say("open example.com")
        XCTAssertEqual(opened, "It's open on their phone.")
        guard case .browser(let page)? = surface.top else { return XCTFail("no browser") }
        XCTAssertEqual(page.site, "example.com")
        let pointed = await say("where do I add one")
        XCTAssertTrue(pointed.hasPrefix("It's glowing on their screen."), pointed)
        let pressed = await say("yes")
        XCTAssertEqual(pressed, "Pressed, once.")
        XCTAssertEqual(page.web.title, "Pressed 1")
        await page.go("https://other.example.com/", by: .person)
        XCTAssertEqual(page.note, "That stays closed: it isn't the made-up page.")
        XCTAssertEqual(MadeUpSite.loaded, ["https://example.com/"])
        let closed = await say("close it")
        XCTAssertEqual(closed, "The browser is closed.")
        XCTAssertNil(surface.top)

        XCTAssertEqual(inbox.coming.map(\.text), ["Bins out"])
        XCTAssertTrue(inbox.needsThem)
        let up = await say("my messages, please")
        XCTAssertEqual(up, "They're up.")
        XCTAssertEqual(surface.top?.what, "messages")
        XCTAssertEqual(inbox.unread.map(\.title).sorted(), ["Another phone tried", "The porch door"])
        inbox.opened(inbox.messages.filter { $0.title == "The porch door" }.map(\.id))
        inbox.opened(inbox.messages.filter { $0.only_at_the_mac == true }.map(\.id))
        surface.putAway()
        var theirs: [Message] = []
        for _ in 0..<200 {
            theirs = try await there.feed(since: "", wait: false).messages ?? []
            if theirs.allSatisfy(\.read) { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(theirs.count, 2)
        XCTAssertTrue(theirs.allSatisfy { $0.read && $0.new != true })
        XCTAssertNil(settings.trouble)
    }
}
