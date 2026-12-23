// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import SwiftUI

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

/// What's up on the phone over the conversation: a document, the list of them,
/// or one of the app's screens. They pile up, and putting one away shows what
/// was there before. The person opens and closes them, and so does the Mac.
///
/// The assistant says something is up only when this phone has said so, so
/// nothing is said to be up until its view is really there to be seen.
@MainActor
final class Surface: ObservableObject {
    enum Thing: Equatable {
        case document(CanvasPage)
        case documents([SavedDocument])
        case panel(PanelPage)

        /// Its name for the Mac (ui_control.SEEN).
        var what: String {
            switch self {
            case .document: return "document"
            case .documents: return "documents"
            case .panel(let p): return p.panel
            }
        }

        var title: String {
            switch self {
            case .document(let d): return d.title
            case .documents: return "Documents"
            case .panel(let p): return p.title
            }
        }

        /// What has been drawn once this has been. A document's changes with every figure in it.
        var mark: String {
            if case .document(let d) = self { return d.go }
            return what
        }
    }

    /// What this app can draw, as the Mac asks it to be said (assistant/app_versions.py).
    static let can = ["documents", "panels"]
    /// How long what's up may go without being asked for again.
    static let fresh: Double = 60
    /// How long a command waits for its screen to be there. The Mac waits six seconds.
    static let drawIn: TimeInterval = 4

    @Published private(set) var layers: [Thing] = []
    /// What they tapped, while it's fetched.
    @Published private(set) var opening: String?
    /// Why that didn't come.
    @Published private(set) var note: String?
    /// The parts of panels that are folded away.
    @Published private(set) var folded: Set<String> = []
    /// Goes up each time they open something themselves.
    @Published private(set) var byHand = 0

    /// What of the phone's own is over all of this: "settings", or "other".
    var cover: String? {
        didSet {
            guard cover != oldValue else { return }
            if cover == nil, let there { drew(there) }
            tell()
            cover == nil ? follow() : stopFollowing()
        }
    }

    let settings: SettingsStore
    private let sleep: (Double) async -> Void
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
    /// Documents they put away that the Mac hasn't heard about.
    private var toClose: [String] = []
    private var closing = false
    private var looked = false
    private var lastShown: String?
    private var telling: Task<Void, Never>?
    private var following: Task<Void, Never>?
    private var refreshing: Task<Void, Never>?
    private var whose: Data?
    private var watch: AnyCancellable?

    init(settings: SettingsStore,
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        self.settings = settings
        self.sleep = sleep
        whose = settings.pairing?.key
        watch = settings.$held.sink { [weak self] held in MainActor.assumeIsolated { self?.pairedAs(held.pairing?.key) } }
    }

    var top: Thing? { layers.last }

    /// What there is to open, by the phone's menu.
    var panels: [SurfacePanel] { SurfacePanel.allCases.filter { p in p.item.map { settings.me?.menu[$0] == true } ?? true } }
    var hasDocuments: Bool { settings.me?.menu["documents"] == true }

    // MARK: whose it is

    /// Another Mac, or none any more: nothing of the last one's stays.
    private func pairedAs(_ key: Data?) {
        guard key != whose else { return }
        whose = key
        stopFollowing()
        [telling, refreshing, told].forEach { $0?.cancel() }
        (telling, refreshing, told, toldGo, lastShown, looked) = (nil, nil, nil, nil, nil, false)
        (layers, opening, note, folded, toClose, done, drawn) = ([], nil, nil, [], [], DoneCommands(), nil)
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
                let what = cover ?? top?.what ?? "conversation"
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

    /// Theirs to do: the one on top, and what was under it is back.
    func putAway() {
        guard let top else { return }
        note = nil
        away { $0.what == top.what }
        keepFresh(now: true)
    }

    private func away(_ which: (Thing) -> Bool) {
        for case .document(let d) in layers.filter(which) { toClose.append(d.key) }
        layers.removeAll(where: which)
        changed()
        Task { await tellClosed() }
    }

    private func tellClosed() async {
        guard !closing else { return }
        closing = true
        defer { closing = false }
        let mine = whose
        while mine == whose, let key = toClose.first, let client = settings.makeClient() {
            do { try await client.closedDocument(key) } catch {
                guard mine == whose else { return }
                quieted(error)
                guard Surface.isFinal(error) else { return }           // said again once the Mac answers
            }
            if mine == whose { toClose.removeAll { $0 == key } }
        }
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

    private func open(_ what: String, orElse: String = DoorError.notHere.words, _ get: @escaping (BridgeClient) async throws -> Thing) {
        note = nil
        byHand += 1
        turn += 1
        guard let client = settings.makeClient() else { return }
        opening = what
        let mine = whose, this = turn
        Task {
            var got: Thing?, why: DoorError?
            do { got = try await get(client) } catch { why = error as? DoorError ?? .trouble }
            guard mine == whose, this == turn else { return }      // they've tapped something else since
            opening = nil
            if let got { put(got) }
            switch why {
            case nil: break
            case .noAnswer, .anotherLogin, .notPaired, .clock: settings.saw(why)
            case .notHere: note = orElse
            case let why?: note = why.words
            }
        }
    }

    // MARK: keeping it fresh

    /// Asks again for what's on top each minute, from `now` or a minute from now.
    private func keepFresh(now: Bool = false) {
        refreshing?.cancel()
        refreshing = nil
        guard onScreen, top != nil else { return }
        refreshing = Task {
            if !now { await sleep(Surface.fresh) }
            while !Task.isCancelled, settings.mayAsk, let client = settings.makeClient() {
                await refresh(client)
                await sleep(Surface.fresh)
            }
        }
    }

    private func refresh(_ client: BridgeClient) async {
        guard let was = top else { return }
        let mine = whose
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
            }
        } catch { if mine == whose { quieted(error) } }          // what's up stays, and says when it's from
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
            if case .page(let page) = got, layers.isEmpty, opening == nil, !toClose.contains(page.key) { put(.document(page)) }
        } catch {
            guard !Task.isCancelled else { return }
            if error as? DoorError == .notHere { looked = true }       // documents aren't on this phone's menu
            quieted(error)
        }
    }

    /// Does one, once, and says what came of it. One that broke off isn't
    /// answered: the Mac hands it over again.
    func take(_ c: ScreenCommand, _ client: BridgeClient) async {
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
        case ("show", "conversation"), ("show", "home"):       // it has no other first screen yet
            away { _ in true }
            return .done
        case ("show", "document"):
            return await show {
                guard case .page(let page) = try await client.document() else { return nil }
                return .document(page)
            } isIt: { if case .document(let d) = $0 { return c.document == nil || d.id == c.document } else { return false } }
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
        let end = Date().addingTimeInterval(Surface.drawIn)
        while drawn != thing.mark, top?.what == thing.what, Date() < end, !Task.isCancelled { await sleep(0.05) }
        guard isSeen, !Task.isCancelled else { return nil }
        guard drawn == top?.mark, top?.what == thing.what else { return .trouble }
        if case .document(let page) = thing, !page.isWhole { return .part }
        await told?.value                     // the Mac hears that it's drawn first
        if case .document = thing, toldGo == nil { return nil }
        return isIt(thing) ? .done : .gone
    }
}

// MARK: - showing it

/// What's on top, under its title.
struct SurfaceStage: View {
    @ObservedObject var surface: Surface
    let thing: Surface.Thing

    var body: some View {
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
        .task(id: thing.mark) { surface.drew(thing.mark) }
        .onDisappear { surface.tookDown(thing.mark) }
    }

    @ViewBuilder
    private var content: some View {
        switch thing {
        case .document(let page): CanvasView(page: page) { surface.open($0) }
        case .documents(let saved): DocumentsView(saved: saved, opening: surface.opening) { surface.openDocument($0) }
        case .panel(let page): PanelView(page: page, folded: surface.folded) { surface.fold($0) }.id(page.panel)
        }
    }
}

/// The app's screens, to open by hand.
struct SurfaceMenu: View {
    @ObservedObject var surface: Surface

    var body: some View {
        Menu {
            if surface.hasDocuments { Button { surface.openDocuments() } label: { Label("Documents", systemImage: "doc.text") } }
            ForEach(surface.panels) { p in Button { surface.open(p) } label: { Label(p.name, systemImage: p.picture) } }
        } label: {
            if surface.opening != nil { ProgressView() } else { Image(systemName: "square.grid.2x2") }
        }
        .accessibilityLabel("Screens")
        .accessibilityIdentifier("screens")
    }
}
