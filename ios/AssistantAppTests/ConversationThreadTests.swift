// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import XCTest
@testable import AssistantApp

/// The Mac, made up: it answers each request as the test says, a piece at a time.
final class TalkingMac: URLProtocol {
    enum Does {
        case answers(Int, Data)
        /// Then the connection goes on, saying nothing more.
        case begins([Data])
        case drops([Data])
        case ends([Data])
    }
    struct Asked: Equatable {
        let what: String
        let query: [String: String]
        let body: Data

        var said: [String: Any] { (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] ?? [:] }
    }

    /// By "POST /say". What isn't here isn't at the Mac.
    static var does: [String: (Asked) -> Does] = [:]
    static var asked: [Asked] = []
    private static var held: [String: TalkingMac] = [:]

    static func start() {
        (does, asked, held) = ([:], [], [:])
        does["GET /thread"] = { _ in .answers(200, Data(#"{"entries": [], "more": false}"#.utf8)) }
        does["GET /feed"] = { _ in .begins([]) }
    }

    /// More of an answer that had begun.
    static func more(_ what: String, _ pieces: [Data], ends: Bool = false) {
        guard let on = held[what] else { return }
        pieces.forEach { on.client?.urlProtocol(on, didLoad: $0) }
        if ends { on.client?.urlProtocolDidFinishLoading(on) }
    }

    static func drop(_ what: String) {
        guard let on = held[what] else { return }
        on.client?.urlProtocol(on, didFailWithError: URLError(.networkConnectionLost))
    }

    static func all(_ what: String) -> [Asked] { asked.filter { $0.what == what } }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    override func startLoading() {
        let parts = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)!, what = "\(request.httpMethod!) \(parts.path)"
        var body = Data(), some = [UInt8](repeating: 0, count: 4096)
        if let stream = request.httpBodyStream {
            stream.open()
            while case let n = stream.read(&some, maxLength: some.count), n > 0 { body.append(contentsOf: some[..<n]) }
            stream.close()
        }
        let query = Dictionary(uniqueKeysWithValues: (parts.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        let asked = Asked(what: what, query: query, body: body)
        DispatchQueue.main.sync {
            TalkingMac.asked.append(asked)
            let does = TalkingMac.does[what]?(asked) ?? .answers(404, Data("{}".utf8))
            switch does {
            case .answers, .ends: break       // done with: there's no more of it
            default: TalkingMac.held[what] = self
            }
            self.answer(does)
        }
    }

    private func answer(_ does: Does) {
        func head(_ status: Int) {
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1",
                                                                  headerFields: ["Content-Type": "application/octet-stream"])!,
                                cacheStoragePolicy: .notAllowed)
        }
        func load(_ pieces: [Data]) { pieces.forEach { client?.urlProtocol(self, didLoad: $0) } }
        switch does {
        case .answers(let status, let data):
            head(status)
            load([data])
            client?.urlProtocolDidFinishLoading(self)
        case .begins(let pieces):
            head(200)
            load(pieces)
        case .ends(let pieces):
            head(200)
            load(pieces)
            client?.urlProtocolDidFinishLoading(self)
        case .drops(let pieces):
            if !pieces.isEmpty {
                head(200)
                load(pieces)
            }
            client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost))
        }
    }
}

@MainActor
final class QuietSound: Sounding {
    var onEnd: ((Bool) -> Void)?
    var did: [String] = []
    func start() { did.append("start") }
    func pause() { did.append("pause") }
    func resume() { did.append("resume") }
    func restart() { did.append("restart") }
    func stop() { did.append("stop") }
}

@MainActor
final class MadeUpMic: Microphone {
    var onEnd: ((Bool) -> Void)?
    var clip = Clip(pcm: Data(count: 64_000), spoken: 1.8)
    var trouble: MicTrouble?
    var isOpen = false
    var isAllowed = true
    var spoken = 0.0
    var under = false
    /// How long it takes to open, in billionths of a second.
    var slow: UInt64 = 0

    func open(under: Bool) async throws {
        if slow > 0 { try? await Task.sleep(nanoseconds: slow) }
        if let trouble { throw trouble }
        (isOpen, self.under) = (true, under)
    }
    func close() -> Clip {
        isOpen = false
        return clip
    }
}

@MainActor
final class MadeUpVoice: PhoneVoice {
    var onEnd: (() -> Void)?
    var said: [String] = []
    var stops = 0
    func say(_ words: String) { said.append(words) }
    func stop() { stops += 1 }
}

/// A whole conversation, with everything around it made up.
@MainActor
class TalkCase: XCTestCase {
    var talk: Conversation!
    var settings: SettingsStore!
    var player: AudioPlayer!
    var sounds: [QuietSound] = []
    var mic = MadeUpMic()
    var voice = MadeUpVoice()
    var inEars = false
    var clock = Date()
    var folder: URL!
    let events = PassthroughSubject<SoundEvent, Never>()

    override func setUp() async throws {
        TalkingMac.start()
        (sounds, mic, voice, inEars, clock) = ([], MadeUpMic(), MadeUpVoice(), false, Date())
        folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        UserDefaults().removePersistentDomain(forName: "talk-tests")
        let key = PhoneKey(point: Data(count: 65), saved: Data([7]), sign: { _ in Data([1]) })
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [TalkingMac.self]
        let session = URLSession(configuration: c)
        var data: Data? = try JSONEncoder().encode(Held(pairing: Pairing(host: "home-mac.made-up.ts.net", port: 443, key: key.saved,
                                                                         assistant: "Juniper")))
        settings = SettingsStore(kept: .init(ready: { true }, read: { data.map(KeychainHelper.Found.item) ?? .nothing },
                                             write: { data = $0; return true }, delete: { data = nil; return true }),
                                 client: { BridgeClient(host: $0.host, port: $0.port, key: key, session: session, now: { self.clock }) }, now: { self.clock })
        open()
    }

    override func tearDown() async throws {
        talk.wentAway()
        talk = nil
        try? FileManager.default.removeItem(at: folder)
    }

    /// The app, opened (again).
    func open() {
        player = AudioPlayer(events: events)
        player.take = {}
        player.letGo = {}
        player.make = { [unowned self] _ in
            sounds.append(QuietSound())
            return sounds.last!
        }
        talk = Conversation(settings: settings, player: player, microphone: mic, voice: voice,
                            store: PendingStore(file: folder.appendingPathComponent("waiting.json"), now: clock), kept: KeptSpeech(folder: folder),
                            saved: UserDefaults(suiteName: "talk-tests")!, inEars: { self.inEars }, now: { self.clock },
                            sleep: { s in
                                await MainActor.run { self.clock += s }
                                try? await Task.sleep(nanoseconds: 1_000_000)
                            })
    }

    func until(_ what: String = "", _ yes: () -> Bool, file: StaticString = #filePath, line: UInt = #line) async {
        for _ in 0..<500 where !yes() { try? await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertTrue(yes(), "never happened: \(what)", file: file, line: line)
    }

    /// Says it with the button.
    func speak() async {
        talk.openMic()
        await until("the microphone opens") { talk.mic == .open }
        talk.closeMic()
    }

    func type(_ words: String) {
        talk.draft = words
        talk.send()
    }

    static func page(_ rows: [[String: Any]], more: Bool = false) -> TalkingMac.Does {
        .answers(200, try! JSONSerialization.data(withJSONObject: ["entries": rows, "more": more]))
    }

    static func row(_ at: Double, _ text: String, me: Bool = false, _ message: String? = nil) -> [String: Any] {
        var r: [String: Any] = ["at": at, "from_assistant": !me, "text": text, "device": "Sam's test phone"]
        r["message"] = message
        return r
    }

    var pieces: [[String]] { talk.turns.map { $0.pieces.map(\.words) } }
}

@MainActor
final class ConversationThreadTests: TalkCase {
    private func page(_ at: [Double], more: Bool = false) -> ThreadPage {
        ThreadPage(entries: at.map { Entry(at: $0, from_assistant: false, text: "\($0)", device: nil, kind: nil, message: "m\($0)") }, more: more)
    }

    func testPagesFitTogether() {
        var t = ConversationThread()
        t.newest(page([5, 6, 7], more: true))
        t.older(page([3, 4], more: true))
        XCTAssertEqual(t.entries.map(\.at), [3, 4, 5, 6, 7])
        t.newest(page([6, 7, 8]))
        XCTAssertEqual(t.entries.map(\.at), [3, 4, 5, 6, 7, 8])
        XCTAssertTrue(t.more)
        t.newest(page([20, 21], more: true))                                // a hole nobody would see
        XCTAssertEqual(t.entries.map(\.at), [20, 21])
        t.older(page([]))
        XCTAssertFalse(t.more)
        let turn = Turn(id: "m21.0", at: Date(), pieces: [], spoken: false)
        XCTAssertEqual(t.rows(besides: [turn]).map(\.entry.at), [20])
        t.newest(page([22, 22]))
        XCTAssertEqual(Set(t.rows(besides: []).map(\.id)).count, 2)
    }

    func testSomethingTyped() async {
        TalkingMac.does["POST /say"] = { _ in
            .ends([Sent.j(["heard": "what's it like out"]), Sent.j(["said": "Sunny.", "n": 1]), Sent.j(["done": "answered"])])
        }
        TalkingMac.does["GET /thread"] = { _ in
            let m = TalkingMac.all("POST /say").first?.said["id"] as? String
            return TalkCase.page(m.map { [TalkCase.row(5, "what's it like out", me: true, $0), TalkCase.row(6, "Sunny.", $0)] } ?? [])
        }
        type("  what's it like out ")
        XCTAssertEqual(talk.draft, "")
        XCTAssertEqual(pieces, [["what's it like out"]])
        await until("the thread has it") { talk.turns.isEmpty }
        XCTAssertEqual(talk.rows.map(\.entry.text), ["what's it like out", "Sunny."])
        let said = TalkingMac.all("POST /say")
        XCTAssertEqual(said.count, 1)
        XCTAssertEqual(said[0].said["text"] as? String, "what's it like out")
        XCTAssertEqual(said[0].said["sound"] as? Bool, false)
        XCTAssertEqual(said[0].said["id"] as? String, talk.newest)
        XCTAssertEqual(sounds.count, 0)
        type("   ")
        type(String(repeating: "x", count: 20_001))
        XCTAssertEqual(talk.note, Pending.Why.tooLong.words)
        XCTAssertEqual(talk.draft.count, 20_001)
        XCTAssertEqual(TalkingMac.all("POST /say").count, 1)
    }

    func testSomethingSaid() async {
        TalkingMac.does["POST /talk"] = { _ in .begins([Sent.j(["heard": "what's the weather"])]) }
        await speak()
        let id = talk.newest
        await until("it's heard") { pieces == [["what's the weather"]] }
        XCTAssertEqual(TalkingMac.asked.first { $0.what == "POST /talk" }, .init(what: "POST /talk", query: ["id": id, "sound": "1"],
                                                                                body: mic.clip.pcm))
        XCTAssertNil(KeptSpeech(folder: folder).read(id))                   // the words are what's kept now
        XCTAssertFalse(mic.isOpen)
        mic.clip = Clip(pcm: Data(count: 200))
        await speak()
        XCTAssertNotNil(talk.note)
        XCTAssertEqual(TalkingMac.all("POST /talk").count, 1)
        mic.trouble = .notAllowed
        talk.openMic()
        await until("it says why") { talk.note == MicTrouble.notAllowed.words }
        XCTAssertEqual(talk.mic, .shut)
    }

    func testAQuestionWaitsForItsAnswer() async {
        let q: [String: Any] = ["ask": ["id": "0a1b2c3d", "text": "Can I turn on the lamp?", "seconds": 300], "n": 1]
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["heard": "the lamp"]), Sent.j(q)]) }
        type("the lamp")
        await until("it asks") { talk.asking?.question.id == "0a1b2c3d" }
        XCTAssertEqual(pieces, [["the lamp", "Can I turn on the lamp?"]])

        // Said, and not made out: it goes on waiting.
        TalkingMac.does["POST /talk"] = { _ in .answers(200, Data(#"{"heard": "", "ok": false}"#.utf8)) }
        await speak()
        await until("it says so") { talk.note != nil }
        XCTAssertEqual(TalkingMac.all("POST /talk").map(\.query), [["answers": "0a1b2c3d"]])
        XCTAssertNotNil(talk.asking)

        // Typed, with the first try lost on the way.
        TalkingMac.does["POST /answer"] = { _ in
            TalkingMac.all("POST /answer").count == 1 ? .drops([]) : .answers(200, Data(#"{"ok": true}"#.utf8))
        }
        type("yes")
        await until("it's answered") { talk.asking == nil }
        XCTAssertEqual(TalkingMac.all("POST /answer").map { $0.said as? [String: String] },
                       Array(repeating: ["question": "0a1b2c3d", "words": "yes"], count: 2))
        await until("it's in the conversation") { pieces == [["the lamp", "Can I turn on the lamp?", "yes"]] }
        XCTAssertEqual(TalkingMac.all("POST /say").count, 1)
    }

    func testAnAnswerThatCameTooLateIsntAMessage() async {
        let q: [String: Any] = ["ask": ["id": "0a1b2c3d", "text": "Can I turn on the lamp?", "seconds": 300], "n": 1]
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["heard": "the lamp"]), Sent.j(q)]) }
        TalkingMac.does["POST /answer"] = { _ in .answers(409, Data("{}".utf8)) }
        type("the lamp")
        await until("it asks") { talk.asking != nil }
        let got = await talk.answer("Yes")
        XCTAssertFalse(got)
        XCTAssertNil(talk.asking)
        XCTAssertNotNil(talk.note)
        XCTAssertEqual(TalkingMac.all("POST /say").count, 1)
    }

    func testBeingCutOffIsNeverSentByItself() async {
        talk.openMic()
        await until("the microphone opens") { talk.mic == .open }
        mic.onEnd?(false)                                                   // a call
        XCTAssertEqual(talk.mic, .shut)
        XCTAssertEqual(talk.turns.map(\.state), [.waits(.cutOff)])
        let id = talk.turns[0].id
        open()                                                              // closed, and opened again
        talk.cameBack()
        await until("it looks around") { !TalkingMac.all("GET /feed").isEmpty }
        XCTAssertEqual(talk.turns.map(\.state), [.waits(.cutOff)])
        XCTAssertEqual(TalkingMac.all("POST /talk").count, 0)
        XCTAssertEqual(TalkingMac.all("GET /reply").count, 0)

        TalkingMac.does["POST /talk"] = { _ in .begins([Sent.j(["heard": "hello"])]) }
        talk.sendAgain(id)
        await until("it's sent") { pieces == [["hello"]] }
        XCTAssertEqual(TalkingMac.all("POST /talk").first?.query["id"], id)
    }

    func testOneTheMacLostIsSentAsANewOne() async {
        TalkingMac.does["POST /say"] = { _ in .ends([Sent.j(["heard": "do it"]), Sent.j(["done": "lost"])]) }
        type("do it")
        await until("it's lost") { talk.turns.first?.state == .waits(.lost) }
        let id = talk.turns[0].id
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["heard": "do it"])]) }
        talk.sendAgain(id)
        await until("it's sent") { TalkingMac.all("POST /say").count == 2 }
        XCTAssertNotEqual(TalkingMac.all("POST /say")[1].said["id"] as? String, id)
        XCTAssertEqual(talk.turns.count, 1)
        talk.throwAway(talk.newest)                                         // it's on its way: nothing to throw away
        XCTAssertEqual(talk.turns.count, 1)
    }

    func testWordsNobodyCouldMakeOut() async {
        TalkingMac.does["POST /talk"] = { _ in .ends([Sent.j(["heard": ""]), Sent.j(["done": "nothing"])]) }
        await speak()
        await until("it's kept") { talk.turns.first?.state == .waits(.noWords) }
        XCTAssertNotNil(KeptSpeech(folder: folder).read(talk.turns[0].id))
        talk.throwAway(talk.turns[0].id)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: folder.path).filter { $0.hasSuffix("pcm") }, [])
        mic.clip.spoken = 0.4                                               // a cough
        await speak()
        await until("it says so") { talk.note != nil && talk.turns.isEmpty }
    }

    func testOpenedAgainItAsksForTheAnswer() async {
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["heard": "a long one"])]) }
        type("a long one")
        await until("it's on") { talk.turns.first?.state == .working }
        let id = talk.newest
        TalkingMac.does["GET /reply"] = { _ in
            .begins([Sent.j(["heard": "a long one"]), Sent.j(["said": "Here.", "n": 1]), Sent.j(["done": "answered"])])
        }
        open()
        XCTAssertEqual(pieces, [["a long one"]])
        talk.cameBack()
        await until("it's all there") { pieces == [["a long one", "Here."]] }
        XCTAssertEqual(TalkingMac.all("GET /reply").first?.query, ["id": id, "from": "0"])
        XCTAssertEqual(TalkingMac.all("POST /say").count, 1)
    }

    func testAfterALongSilenceItGoesOnWhereItWas() async {
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["heard": "a long one"]), Sent.j(["said": "One.", "n": 1])]) }
        TalkingMac.does["GET /reply"] = { _ in .drops([]) }
        type("a long one")
        await until("some of it's here") { pieces == [["a long one", "One."]] }
        TalkingMac.drop("POST /say")
        await until("it gives up for now") { !talk.isBusy }
        XCTAssertEqual(settings.trouble, .noAnswer)
        XCTAssertTrue(talk.isOn)
        TalkingMac.does["GET /reply"] = { _ in .ends([Sent.j(["said": "Two.", "n": 2]), Sent.j(["done": "answered"])]) }
        talk.cameBack()
        await until("it's over") { !talk.isOn }
        XCTAssertEqual(pieces, [["a long one", "One.", "Two."]])
        XCTAssertEqual(TalkingMac.all("GET /reply").last?.query["from"], "2")
    }

    func testBeforeTheFirstUnlockNothingIsThrownAway() async throws {
        talk.openMic()
        await until("the microphone opens") { talk.mic == .open }
        mic.onEnd?(false)
        let id = talk.turns[0].id, f = folder.appendingPathComponent("waiting.json")
        try FileManager.default.setAttributes([.posixPermissions: 0], ofItemAtPath: f.path)
        open()
        XCTAssertTrue(talk.turns.isEmpty)
        XCTAssertNotNil(KeptSpeech(folder: folder).read(id))
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: f.path)
        talk.cameBack()
        XCTAssertEqual(talk.turns.map(\.id), [id])
        XCTAssertEqual(PendingStore(file: f).all.map(\.id), [id])
    }

    func testAPhoneTheMacDoesntKnowStopsAskingByItself() async {
        TalkingMac.does["GET /feed"] = { _ in .answers(401, Data("{}".utf8)) }
        TalkingMac.does["GET /thread"] = { _ in .answers(401, Data("{}".utf8)) }
        talk.cameBack()
        await until("it's told") { settings.trouble == .notPaired }
        try? await Task.sleep(nanoseconds: 200_000_000)
        let n = TalkingMac.asked.count
        XCTAssertLessThanOrEqual(n, 4)
        for _ in 0..<5 { talk.cameBack() }
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(TalkingMac.asked.count, n)
        TalkingMac.does["POST /say"] = { _ in .answers(401, Data("{}".utf8)) }
        type("hello")
        await until("it isn't sent") { talk.turns.first?.state == .waits(.notSent) }
        XCTAssertEqual(TalkingMac.asked.count, n + 1)                        // one try, not two
    }

    func testNothingStaysOnceItsAnotherMacs() async {
        TalkingMac.does["POST /talk"] = { _ in .begins([Sent.j(["heard": "a secret"])]) }
        await speak()
        await until("it's heard") { !pieces.isEmpty && !pieces[0].isEmpty }
        talk.draft = "half a thought"
        XCTAssertTrue(settings.forget())
        XCTAssertTrue(talk.turns.isEmpty)
        XCTAssertEqual(talk.draft, "")
        XCTAssertTrue(PendingStore(file: folder.appendingPathComponent("waiting.json")).all.isEmpty)
    }

    func testFinishedJobsAreToldOnceInAQuietMoment() async {
        TalkingMac.does["GET /feed"] = { asked in
            asked.query["since"] == "" ? .answers(200, Data(#"{"mark": "m1", "finished": [{"id": "j1", "name": "Tidy", "state": "done"}]}"#.utf8))
                : .answers(200, Data(#"{"mark": "m1", "same": true}"#.utf8))
        }
        TalkingMac.does["POST /finished"] = { _ in .ends([Sent.j(["done": "nothing"])]) }
        talk.draft = "in the middle of typing"
        talk.cameBack()
        await until("it hears of it") { TalkingMac.all("GET /feed").count > 2 }
        XCTAssertEqual(TalkingMac.all("POST /finished").count, 0)
        talk.draft = ""
        await until("it asks") { TalkingMac.all("POST /finished").count == 1 }
        XCTAssertEqual(TalkingMac.all("POST /finished")[0].said["sound"] as? Bool, false)
        let n = TalkingMac.all("GET /feed").count
        await until("it goes on") { TalkingMac.all("GET /feed").count > n + 3 }
        XCTAssertEqual(TalkingMac.all("POST /finished").count, 1)
        XCTAssertTrue(talk.turns.isEmpty)
        for what in ["POST /shown", "POST /seen", "POST /holding"] { XCTAssertEqual(TalkingMac.all(what).count, 0) }
    }

    func testJobsWhoseTellingWasCutOffAreToldLater() async {
        TalkingMac.does["GET /feed"] = { asked in
            asked.query["since"] == "" ? .answers(200, Data(#"{"mark": "m1", "finished": [{"id": "j1"}]}"#.utf8))
                : .answers(200, Data(#"{"mark": "m1", "same": true}"#.utf8))
        }
        TalkingMac.does["POST /finished"] = { _ in .ends([Sent.j(["done": "stopped"])]) }
        talk.cameBack()
        await until("it asks") { TalkingMac.all("POST /finished").count == 1 }
        let n = TalkingMac.all("GET /feed").count
        await until("it goes on") { TalkingMac.all("GET /feed").count > n + 3 }
        XCTAssertEqual(TalkingMac.all("POST /finished").count, 1)
        clock += 61
        await until("it asks again") { TalkingMac.all("POST /finished").count == 2 }
    }
}
