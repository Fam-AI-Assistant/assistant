// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import SwiftUI
import WebKit

/// One of the app's own screens that the Mac lays out in rows.
enum SurfacePanel: String, CaseIterable, Identifiable {
    case weather, scores, news, markets, plan, jobs

    var id: String { rawValue }

    var name: String {
        switch self {
        case .weather: return "Weather"
        case .scores: return "Scores"
        case .news: return "News"
        case .markets: return "Markets"
        case .plan: return "Plan usage"
        case .jobs: return "Background jobs"
        }
    }

    var picture: String {
        switch self {
        case .weather: return "cloud.sun"
        case .scores: return "sportscourt"
        case .news: return "newspaper"
        case .markets: return "chart.line.uptrend.xyaxis"
        case .plan: return "gauge"
        case .jobs: return "clock.arrow.circlepath"
        }
    }

    /// What has to be on in the phone's menu.
    var item: String? {
        switch self {
        case .plan: return "usage"
        case .jobs: return "jobs"
        default: return nil
        }
    }
}

/// What's up on the phone: a document, the list of them, pictures, the browser,
/// or one of the app's screens. They pile up, and putting one away shows what
/// was there before. Under them all is the first screen or the conversation.
/// The person opens and closes them, and so does the Mac.
///
/// The assistant says something is up only when this phone has said so, so
/// nothing is said to be up until its view is really there to be seen.
@MainActor
final class Surface: ObservableObject {
    enum Thing: Equatable {
        case document(CanvasPage)
        case documents([SavedDocument])
        case panel(PanelPage)
        case pictures(PictureSet)
        case browser(BrowserSession)
        case messages
        case map(MapPage)

        /// Its name for the Mac (ui_control.SEEN).
        var what: String {
            switch self {
            case .document: return "document"
            case .documents: return "documents"
            case .panel(let p): return p.panel
            case .pictures: return "pictures"
            case .browser: return "browser"
            case .messages: return "messages"
            case .map: return "map"
            }
        }

        var title: String {
            switch self {
            case .document(let d): return d.title
            case .documents: return "Documents"
            case .panel(let p): return p.title
            case .pictures(let p): return p.words.isEmpty ? "Pictures" : p.words.prefix(1).uppercased() + p.words.dropFirst()
            case .browser: return "Browser"
            case .messages: return "Messages"
            case .map: return "The family map"
            }
        }

        /// What has been drawn once this has been. A document's changes with every figure in it.
        var mark: String {
            switch self {
            case .document(let d): return d.go
            case .pictures(let p): return "pictures \(p.key)"
            default: return what
            }
        }
    }

    /// What this app can draw, as the Mac asks it to be said (assistant/app_versions.py).
    static let can = ["documents", "panels", "pictures", "browser", "map"]
    /// How long what's up may go without being asked for again.
    static let fresh: Double = 60
    /// The same for the map, while somebody on it is in a car.
    static let freshOnTheRoad: Double = 15
    /// How long a command waits for its screen to be there. The Mac waits six seconds.
    static let drawIn: TimeInterval = 4

    @Published private(set) var layers: [Thing] = []
    /// Whether the first screen is under it all, or the conversation.
    @Published private(set) var atHome = true
    /// What the first screen has on it, once the Mac has said.
    @Published private(set) var glance: Glance?
    /// What they tapped, while it's fetched.
    @Published private(set) var opening: String?
    /// Why that didn't come.
    @Published private(set) var note: String?
    /// The parts of panels that are folded away.
    @Published private(set) var folded: Set<String> = []
    /// Goes up each time they open something themselves.
    @Published private(set) var byHand = 0
    /// Goes up when a notification, a card or the widget brings them here: whatever is over it goes.
    @Published private(set) var cameFor = 0

    func bringForward() { cameFor += 1 }

    /// Whether this phone may show the family map (LocationSync). When it may not, nothing here says there is one.
    @Published var mapOffered = false {
        didSet { if !mapOffered, layers.contains(where: { $0.what == "map" }) { away { $0.what == "map" } } }
    }

    /// Why the map that's up is empty.
    @Published private(set) var mapTrouble: String?

    /// What of the phone's own is over all of this: "settings", or "other".
    @Published var cover: String? {
        didSet {
            guard cover != oldValue else { return }
            if cover == nil, let there { drew(there) }
            tell()
            cover == nil ? follow() : stopFollowing()
        }
    }

    let settings: SettingsStore
    let inbox: Inbox
    private let sleep: (Double) async -> Void
    private let load: @MainActor (WKWebView, URLRequest) -> Void
    private var onScreen = false
    /// The mark of the view that's there.
    private var there: String?
    /// The mark of what has been there to be seen, since it came up.
    private var drawn: String?
    /// The drawing the Mac was last told of, and the telling.
    private var toldGo: String?
    private var told: Task<Void, Never>?
    private var done = DoneCommands()
    /// Goes up with each thing that's to come up, so a slower one before it is dropped.
    private var turn = 0
    /// Documents and pictures they put away that the Mac hasn't heard about.
    private enum Closed: Equatable { case document(String), pictures(String) }
    private var toClose: [Closed] = []
    private var closing = false
    private var looked = false
    private var lastShown: String?
    private var telling: Task<Void, Never>?
    private var following: Task<Void, Never>?
    private var refreshing: Task<Void, Never>?
    private let rules = BrowserRules()
    /// What the assistant wants done in the browser, one at a time and to its end.
    private var driving: Task<Void, Never>?
    /// Telling the Mac that no page is open any more.
    private var leaving: Task<Void, Never>?
    private var opensAgain = false
    /// One was shut, and the Mac hasn't heard.
    private var owesClosed = false
    private var whose: Data?
    private var watch: AnyCancellable?

    init(settings: SettingsStore, inbox: Inbox? = nil,
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) },
         load: @escaping @MainActor (WKWebView, URLRequest) -> Void = { $0.load($1) }) {
        self.settings = settings
        self.inbox = inbox ?? Inbox(settings: settings, sleep: sleep)
        self.load = load
        self.sleep = sleep
        whose = settings.pairing?.key
        watch = settings.$held.sink { [weak self] held in MainActor.assumeIsolated { self?.pairedAs(held.pairing?.key) } }
    }

    var top: Thing? { layers.last }

    /// What there is to open, by the phone's menu.
    var panels: [SurfacePanel] { SurfacePanel.allCases.filter { p in p.item.map { settings.me?.menu[$0] == true } ?? true } }
    var hasDocuments: Bool { settings.me?.menu["documents"] == true }
    var hasPictures: Bool { settings.me?.menu["web_search"] == true }
    var hasBrowser: Bool { settings.me?.menu["browser"] == true }

    private var page: BrowserSession? { layers.compactMap { if case .browser(let b) = $0 { return b } else { return nil } }.first }

    // MARK: whose it is

    /// Another Mac, or none any more: nothing of the last one's stays.
    private func pairedAs(_ key: Data?) {
        guard key != whose else { return }
        whose = key
        stopFollowing()
        [telling, refreshing, told, leaving].forEach { $0?.cancel() }
        page?.end()
        rules.forget()
        (settings.hasPage, leaving, owesClosed, atHome, glance) = (false, nil, false, true, nil)
        (telling, refreshing, told, toldGo, lastShown, looked) = (nil, nil, nil, nil, nil, false)
        (layers, opening, note, folded, toClose, done, drawn) = ([], nil, nil, [], [], DoneCommands(), nil)
        (mapOffered, mapTrouble) = (false, nil)
    }

    // MARK: on the screen, and off it

    func cameBack() {
        onScreen = true
        lastShown = nil                       // the Mac forgets in a while what a phone that's away had open
        if let there { drew(there) }
        tell()
        follow()
        keepFresh(now: true)
    }

    func wentAway() {
        onScreen = false
        stopFollowing()
        refreshing?.cancel()
        refreshing = nil
        // Where everybody is doesn't stay in the phone, nor in iOS's picture of the app. It's asked for again.
        for (i, thing) in layers.enumerated() { if case .map = thing { layers[i] = .map(.blank) } }
        mapTrouble = nil
    }

    private var isSeen: Bool { onScreen && cover == nil }

    /// The view that showed this is gone.
    func tookDown(_ mark: String) {
        if there == mark { there = nil }
    }

    /// The view that shows this is there. Called again whenever what it shows changes.
    func drew(_ mark: String) {
        there = mark
        guard isSeen, let top, top.mark == mark else { return }
        drawn = mark
        guard case .document(let page) = top, page.isWhole, page.go != toldGo else { return }
        toldGo = page.go
        told = Task { await tellDrawn(page) }
    }

    private func tellDrawn(_ page: CanvasPage) async {
        guard let client = settings.makeClient() else { return }
        do {
            try await client.drew(page)
        } catch DoorError.went(wrong: 409) {
            // It has moved on, or the Mac has started again and forgotten what it sent.
            switch try? await client.document(have: page.go) {
            case .same:
                do { try await client.drew(page) } catch { if toldGo == page.go { toldGo = nil } }
            case .page(let newer): change(page.key, to: newer)
            case .nothing: change(page.key, to: nil)
            case nil: break
            }
        } catch {
            if toldGo == page.go { toldGo = nil }     // said again once the Mac answers
        }
    }

    /// Which screen is open, once each time it changes, and in order.
    private func tell() {
        guard onScreen, telling == nil else { return }
        let mine = whose
        telling = Task {
            while !Task.isCancelled, mine == whose, onScreen, settings.mayAsk, let client = settings.makeClient() {
                let what = cover ?? top?.what ?? (atHome ? "home" : "conversation")
                guard what != lastShown else { break }
                lastShown = what
                do { try await client.showing(what) } catch {
                    if mine == whose { lastShown = nil; quieted(error) }
                    break
                }
            }
            if mine == whose { telling = nil }
        }
    }

    // MARK: putting up and away

    private func put(_ thing: Thing) {
        if case .browser = thing { (settings.hasPage, owesClosed) = (true, false) }
        layers = layers.filter { $0.what != thing.what } + [thing]
        changed()
    }

    private func changed() {
        if drawn != top?.mark { drawn = nil }
        if let there { drew(there) }          // the view may be there already
        tell()
        keepFresh()
    }

    /// The document that was put up by this name is a newer one now, or down.
    private func change(_ key: String, to page: CanvasPage?) {
        guard let i = layers.firstIndex(where: { if case .document(let d) = $0 { return d.key == key } else { return false } }) else { return }
        if let page { layers[i] = .document(page) } else { layers.remove(at: i) }
        changed()
    }

    /// The first screen, or the conversation, with everything else put away.
    func go(home: Bool) {
        note = nil
        if home, !atHome || top != nil { byHand += 1 }
        base(home: home)
    }

    private func base(home: Bool) {
        turn += 1                             // what they had tapped is overtaken
        opening = nil
        atHome = home
        away { _ in true }
        keepFresh(now: true)
    }

    /// Theirs to do: the one on top, and what was under it is back.
    func putAway() {
        guard let top else { return }
        note = nil
        away { $0.what == top.what }
        keepFresh(now: true)
    }

    private func away(_ which: (Thing) -> Bool) {
        var shut: BrowserSession?
        for thing in layers.filter(which) {
            switch thing {
            case .document(let d): toClose.append(.document(d.key))
            case .pictures(let p): toClose.append(.pictures(p.key))
            case .browser(let b): shut = b
            default: break
            }
        }
        layers.removeAll(where: which)
        if let shut { left(shut) }
        changed()
        Task { await tellClosed() }
    }

    private func tellClosed() async {
        guard !closing else { return }
        closing = true
        defer { closing = false }
        let mine = whose
        var told = false
        while mine == whose, let one = toClose.first, let client = settings.makeClient() {
            do {
                switch one {
                case .document(let key): try await client.closedDocument(key)
                case .pictures(let key): try await client.closedPictures(key)
                }
                told = true
            } catch {
                guard mine == whose else { return }
                quieted(error)
                guard Surface.isFinal(error) else { return }           // said again once the Mac answers
            }
            if mine == whose { toClose.removeAll { $0 == one } }
        }
        if told, mine == whose { lookAgain() }                         // the first screen may have said it was up
    }

    /// Saying it again wouldn't help.
    private static func isFinal(_ e: Error) -> Bool {
        switch e as? DoorError {
        case .notHere, .trouble: return true
        case .went(let wrong): return (400..<500).contains(wrong)
        default: return false
        }
    }

    /// Told "not paired", everything that asks by itself goes quiet.
    private func quieted(_ e: Error) {
        if e as? DoorError == .notPaired { settings.saw(.notPaired) }
    }

    func fold(_ name: String) {
        if folded.remove(name) == nil { folded.insert(name) }
    }

    // MARK: opening something by hand

    func open(_ panel: SurfacePanel) { open(panel.rawValue) { .panel(try await $0.panel(panel)) } }

    func openDocuments() { open("documents") { .documents(try await $0.documents()) } }

    func openDocument(_ id: String) {
        open(id, orElse: "That document isn't kept any more.") {
            guard case .page(let page) = try await $0.openDocument(id) else { throw DoorError.trouble }
            return .document(page)
        }
    }

    /// Everything that has come, at one of them if they came for that. One this phone rang has no message until the Mac's list is here.
    func openMessages(at id: String? = nil, reminder key: String? = nil) {
        open("messages") { [inbox] client in
            do { try await inbox.refresh(client) } catch { if !inbox.loaded { throw error } }     // what's here already is better than nothing
            inbox.at = id ?? key.flatMap { inbox.message(about: $0) }      // not before: a list without it would say it isn't kept any more
            return .messages
        }
    }

    func openMap() {
        open("map", orElse: "The family map isn't on for this phone.") { .map(try await $0.familyMap()) }
    }

    func openPictures() {
        open("pictures", orElse: "No pictures are up. Ask for some, and they're here.") {
            guard let set = try await $0.picturesToShow() else { throw DoorError.notHere }
            return .pictures(set)
        }
    }

    /// The browser, at an address they tapped if there is one.
    func openBrowser(_ link: URL? = nil) {
        open("browser") { [weak self] in
            guard let self else { throw DoorError.trouble }
            return .browser(try await self.browser($0))
        } then: { thing in
            if let link, case .browser(let b) = thing { Task { await b.go(link.absoluteString, .link, by: .person) } }
        }
    }

    /// Whether a tap on this one opens something.
    func opens(_ tile: Glance.Tile) -> Bool {
        guard let open = tile.open else { return false }
        return open.what == "document" ? open.id != nil : open.what == "messages" || SurfacePanel(rawValue: open.what) != nil
    }

    func open(_ tile: Glance.Tile) {
        guard opens(tile), let there = tile.open else { return }
        if there.what == "messages" { openMessages() } else if let id = there.id, there.what == "document" { openDocument(id) } else if let panel = SurfacePanel(rawValue: there.what) { open(panel) }
    }

    /// The sharp one of a picture that's up.
    func sharp(_ id: String) async -> UIImage? {
        guard let client = settings.makeClient() else { return nil }
        return try? await client.picture(id, small: false)
    }

    private func open(_ what: String, orElse: String = DoorError.notHere.words, _ get: @escaping (BridgeClient) async throws -> Thing,
                      then: @escaping (Thing) -> Void = { _ in }) {
        note = nil
        byHand += 1
        turn += 1
        guard let client = settings.makeClient() else { return }
        opening = what
        let mine = whose, this = turn
        Task {
            var got: Thing?, why: DoorError?
            do { got = try await get(client) } catch { why = error as? DoorError ?? .trouble }
            guard mine == whose, this == turn else {                // they've tapped something else since
                if case .browser? = got { sayClosed() }
                return
            }
            opening = nil
            if let got {
                put(got)
                then(got)
            }
            switch why {
            case nil: break
            case .noAnswer, .anotherLogin, .notPaired, .clock: settings.saw(why)
            case .notHere: note = orElse
            case let why?: note = why.words
            }
        }
    }

    // MARK: the browser

    /// The one that's open, or a new one with the Mac's rules already in it.
    private func browser(_ client: BridgeClient) async throws -> BrowserSession {
        if let page { return page }
        // "Closed" for the last page must never get there after this one has been read.
        opensAgain = true
        await leaving?.value
        opensAgain = false
        let mine = whose
        let list: WKContentRuleList
        do { list = try await rules.list(client) } catch {
            sayClosed()
            throw error
        }
        guard mine == whose else { throw DoorError.trouble }
        if let page { return page }
        let new = BrowserSession(rules: list, load: load) { [weak self] url, kind, driver in await self?.mayOpen(url, kind, driver) ?? Browser.Verdict() }
        new.shuts = { [weak self, weak new] why in
            guard let self, let new, self.page === new else { return }
            self.away { $0.what == "browser" }
            self.note = "The browser is closed: \(why)."
        }
        return new
    }

    private func mayOpen(_ url: String, _ kind: Browser.Kind, _ driver: Browser.Driver) async -> Browser.Verdict {
        guard let client = settings.makeClient() else { return Browser.Verdict() }
        do { return try await client.mayOpen(url, kind, driver) } catch {
            quieted(error)
            switch error as? DoorError {
            case .notHere: return Browser.Verdict(why: "it isn't switched on for this phone", close: true)
            case .noAnswer: return Browser.Verdict(why: "your Mac checks every page first, and it isn't answering")
            default: return Browser.Verdict()
            }
        }
    }

    /// Shut. The Mac holds the assistant back for as long as it thinks a page is
    /// open, so it's told until it hears.
    private func left(_ session: BrowserSession) {
        session.end()
        settings.hasPage = false
        owesClosed = true
        sayClosed()
    }

    private func sayClosed() {
        guard owesClosed, page == nil else { return }
        let mine = whose, before = leaving
        leaving = Task {
            await before?.value
            for n in 0... {
                guard !Task.isCancelled, mine == whose, !opensAgain, settings.mayAsk, let client = settings.makeClient() else { return }
                do {
                    try await client.closedBrowser()
                    if mine == whose { owesClosed = false }
                    return
                } catch {
                    guard mine == whose else { return }
                    quieted(error)
                    guard !Surface.isFinal(error) else { return owesClosed = false }
                }
                // A moment at a time: they may want it open again before then.
                for _ in 0..<(4 << min(n + 1, 6)) where !opensAgain && !Task.isCancelled { await sleep(0.25) }
            }
        }
    }

    // MARK: keeping it fresh

    /// Asks again for what's on top each minute, from `now` or a minute from now.
    private func keepFresh(now: Bool = false) {
        refreshing?.cancel()
        refreshing = nil
        guard onScreen, top != nil || atHome else { return }
        refreshing = Task {
            await telling?.value              // a phone the Mac doesn't know any more finds out by one question, not three
            if !now { await sleep(Surface.fresh) }
            while !Task.isCancelled, settings.mayAsk, let client = settings.makeClient() {
                await refresh(client)
                await sleep(isOnTheRoad ? Surface.freshOnTheRoad : Surface.fresh)
            }
            if !Task.isCancelled, !settings.mayAsk, top == .map(.blank) { mapTrouble = DoorError.notPaired.words }
        }
    }

    private var isOnTheRoad: Bool { if case .map(let page)? = top { return page.people.contains { $0.dot?.isDriving == true } } else { return false } }

    /// What's on top, asked for again at once.
    func askAgain() {
        mapTrouble = nil
        keepFresh(now: true)
    }

    /// An answer may have changed what's on the first screen.
    func lookAgain() { if top == nil, atHome { keepFresh(now: true) } }

    private func refresh(_ client: BridgeClient) async {
        let mine = whose
        guard let was = top else {
            guard atHome else { return }
            do {
                let got = try await client.home(have: glance?.mark)
                if mine == whose, let got { glance = got }
            } catch { if mine == whose { quieted(error) } }
            return
        }
        func still() -> Bool { mine == whose && !Task.isCancelled && top == was }
        do {
            switch was {
            case .document(let d):
                switch try await client.document(have: d.go) {
                case .same: break
                case .nothing: if still() { change(d.key, to: nil) }
                case .page(let page): if still() { change(d.key, to: page) }
                }
            case .documents:
                let got = try await client.documents()
                if still() { layers[layers.count - 1] = .documents(got) }
            case .panel(let p):
                guard let which = SurfacePanel(rawValue: p.panel) else { break }
                let got = try await client.panel(which)
                if still() { layers[layers.count - 1] = .panel(got) }
            case .pictures(let p):
                let now = try await client.pictures()
                guard still() else { break }
                if now == nil { layers.removeLast(); changed() } else if now?.key != p.key, let new = try await client.picturesToShow(), still() { put(.pictures(new)) }
            case .map:
                let got = try await client.familyMap()
                if still() { (layers[layers.count - 1], mapTrouble) = (.map(got), nil) }
            case .browser, .messages: break   // the conversation's own asking keeps these fresh
            }
        } catch {
            guard mine == whose else { return }
            quieted(error)
            if case .map = was, error as? DoorError == .notHere, still() { away { $0.what == "map" } }       // it isn't theirs to see any more
            else if was == .map(.blank), still() { mapTrouble = (error as? DoorError ?? .trouble).words }
        }                                     // else what's up stays, and says when it's from
    }

    // MARK: what the Mac wants up

    private func stopFollowing() {
        following?.cancel()
        following = nil
    }

    /// Asks for as long as the app is on the screen and nothing of the phone's
    /// own is over it.
    private func follow() {
        guard following == nil, isSeen, settings.mayAsk, let client = settings.makeClient() else { return }
        following = Task {
            await pickUp(client)
            var failures = 0
            while !Task.isCancelled, isSeen, settings.mayAsk {
                do {
                    let got = try await client.commands()
                    failures = 0
                    if !toClose.isEmpty { await tellClosed() }
                    // The Mac answers, so whatever didn't get through is said again.
                    if lastShown == nil { tell() }
                    if toldGo == nil, let there { drew(there) }
                    for c in got where !Task.isCancelled { await take(c, client) }
                    await sleep(0.3)
                } catch {
                    guard !Task.isCancelled else { return }
                    quieted(error)
                    failures += 1
                    await sleep(min(30, pow(2, Double(failures))))
                }
            }
            if !Task.isCancelled { following = nil }
        }
    }

    /// Opened afresh, what they had up when iOS closed the app is up again.
    private func pickUp(_ client: BridgeClient) async {
        guard !looked, layers.isEmpty else { return }
        do {
            let got = try await client.document()
            guard !Task.isCancelled else { return }
            looked = true
            if case .page(let page) = got, layers.isEmpty, opening == nil, !toClose.contains(.document(page.key)) { put(.document(page)) }
        } catch {
            guard !Task.isCancelled else { return }
            if error as? DoorError == .notHere { looked = true }       // documents aren't on this phone's menu
            quieted(error)
        }
    }

    /// Does one, once, and says what came of it. One that broke off isn't
    /// answered: the Mac hands it over again.
    func take(_ c: ScreenCommand, _ client: BridgeClient) async {
        if c.act == "browser" { return drive(c, client) }
        if done[c.id] == nil {
            guard let answer = await act(c, client), !Task.isCancelled else { return }
            done.add(c.id, answer)
        }
        try? await client.did(c.id, done[c.id]!)
    }

    /// Nil when nobody can say yet.
    private func act(_ c: ScreenCommand, _ client: BridgeClient) async -> ScreenAnswer? {
        switch (c.act, c.what) {
        case ("close", let what):
            away { what == nil || $0.what == what }
            return .done
        case ("show", "conversation"), ("show", "home"):
            note = nil
            base(home: c.what == "home")
            return .done
        case ("show", "pictures"):
            return await show { try await client.picturesToShow().map { .pictures($0) } } isIt: { if case .pictures(let p) = $0 { return c.key == nil || p.key == c.key } else { return false } }
        case ("show", "document"):
            return await show {
                guard case .page(let page) = try await client.document() else { return nil }
                return .document(page)
            } isIt: { if case .document(let d) = $0 { return c.document == nil || d.id == c.document } else { return false } }
        case ("show", "messages"):
            return await show { try await inbox.refresh(client); return .messages }
        case ("show", "map"): return await show { .map(try await client.familyMap()) }
        case ("show", "documents"): return await show { .documents(try await client.documents()) }
        case ("show", let what?):
            guard let panel = SurfacePanel(rawValue: what) else { return .notHere }
            return await show { .panel(try await client.panel(panel)) }
        default: return .notHere
        }
    }

    private func show(_ get: () async throws -> Thing?, isIt: (Thing) -> Bool = { _ in true }) async -> ScreenAnswer? {
        let thing: Thing?
        do { thing = try await get() } catch {
            switch error as? DoorError {
            case .notHere: return .notHere
            case .noAnswer, nil: return nil
            default: return .trouble
            }
        }
        guard !Task.isCancelled, isSeen else { return nil }
        guard let thing else { return .gone }
        turn += 1                             // what they had tapped is overtaken
        (opening, note) = (nil, nil)
        put(thing)
        await untilDrawn(thing)
        guard isSeen, !Task.isCancelled else { return nil }
        guard drawn == top?.mark, top?.what == thing.what else { return .trouble }
        if case .document(let page) = thing, !page.isWhole { return .part }
        await told?.value                     // the Mac hears that it's drawn first
        if case .document = thing, toldGo == nil { return nil }
        return isIt(thing) ? .done : .gone
    }

    private func untilDrawn(_ thing: Thing) async {
        let end = Date().addingTimeInterval(Surface.drawIn)
        while drawn != thing.mark, top?.what == thing.what, Date() < end, !Task.isCancelled { await sleep(0.05) }
    }

    /// One in the browser is handed over once and never again. So it's done to
    /// its end whatever else goes on here, and what came of it is said again if
    /// that doesn't get through.
    private func drive(_ c: ScreenCommand, _ client: BridgeClient) {
        guard done[c.id] == nil else { return }
        done.add(c.id, .done)
        let before = driving, mine = whose
        driving = Task {
            await before?.value
            guard mine == whose else { return }
            let how = await driven(c, client)
            for _ in 0..<3 where mine == whose {
                do { return try await client.did(c.id, how) } catch { if Surface.isFinal(error) { return } }
                await sleep(1)
            }
        }
    }

    private func driven(_ c: ScreenCommand, _ client: BridgeClient) async -> Browser.Answer {
        if c.step == "close" {
            away { $0.what == "browser" }
            return Browser.Answer()
        }
        var session = page
        if c.step == "open" {
            do { session = try await browser(client) } catch { return .no("failed") }
        }
        guard let session else { return .no("closed") }
        if top?.what != "browser" {
            // Never on a page they can't see.
            if c.step == "press" || c.step == "type" { return .no("moved") }
            turn += 1
            (opening, note) = (nil, nil)
            put(.browser(session))
        }
        await untilDrawn(.browser(session))
        guard isSeen, drawn == "browser" else { return .no("failed") }
        return await session.does(c)
    }
}

// MARK: - showing it

/// What's on top, under its title.
struct SurfaceStage: View {
    @ObservedObject var surface: Surface
    let location: LocationSync
    let thing: Surface.Thing

    var body: some View {
        VStack(spacing: 0) {
            if case .browser(let session) = thing {
                BrowserScreen(session: session, assistant: surface.settings.assistant) { surface.putAway() }
            } else if case .map = thing {
                titled.plainWhenAway()
            } else {
                titled
            }
        }
        .task(id: thing.mark) { surface.drew(thing.mark) }
        .onDisappear { surface.tookDown(thing.mark) }
    }

    private var titled: some View {
        VStack(spacing: 0) {
            HStack(alignment: .firstTextBaseline) {
                Text(thing.title).font(.title2.weight(.semibold)).lineLimit(2).accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("surfaceTitle")
                Spacer()
                Button { surface.putAway() } label: { Image(systemName: "xmark").font(.body.weight(.semibold)).frame(width: 44, height: 44).contentShape(Rectangle()) }
                    .dynamicTypeSize(...DynamicTypeSize.accessibility1)
                    .accessibilityLabel("Put it away")
                    .accessibilityIdentifier("putAway")
            }
            .padding(.leading)
            .padding(.trailing, 6)
            .frame(maxWidth: ConversationView.widest)
            Divider()
            content.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    @ViewBuilder
    private var content: some View {
        switch thing {
        case .document(let page): CanvasView(page: page) { surface.open($0) }
        case .documents(let saved): DocumentsView(saved: saved, opening: surface.opening) { surface.openDocument($0) }
        case .panel(let page) where page.panel == "jobs": JobDetailView(page: page)
        case .panel(let page) where page.panel == "plan": UsageDashboard(page: page)
        case .panel(let page): PanelView(page: page, folded: surface.folded) { surface.fold($0) }.id(page.panel)
        case .pictures(let set): PicturesView(set: set) { await surface.sharp($0) }.id(set.key)
        case .messages: MessagesView(inbox: surface.inbox, covered: surface.cover != nil)
        case .map(let page): FamilyMapView(location: location, page: page, again: { surface.askAgain() }, trouble: surface.mapTrouble)
        case .browser: EmptyView()            // it has its own top
        }
    }
}

/// The app's screens, to open by hand.
struct SurfaceMenu: View {
    @ObservedObject var surface: Surface

    var body: some View {
        Menu {
            Button { surface.openMessages() } label: { Label("Messages", systemImage: "envelope") }
            if surface.mapOffered { Button { surface.openMap() } label: { Label("The family map", systemImage: "map") } }
            if surface.hasBrowser { Button { surface.openBrowser() } label: { Label("Browser", systemImage: "globe") } }
            if surface.hasDocuments { Button { surface.openDocuments() } label: { Label("Documents", systemImage: "doc.text") } }
            if surface.hasPictures { Button { surface.openPictures() } label: { Label("Pictures", systemImage: "photo.on.rectangle") } }
            ForEach(surface.panels) { p in Button { surface.open(p) } label: { Label(p.name, systemImage: p.picture) } }
        } label: {
            if surface.opening != nil { ProgressView() } else { Image(systemName: "square.grid.2x2") }
        }
        .accessibilityLabel("Screens")
        .accessibilityIdentifier("screens")
    }
}
