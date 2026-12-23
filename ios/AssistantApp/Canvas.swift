// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// A document as the Mac lays it out for a screen (assistant/canvas.py): its
/// words, its cards with their figures filled in, its diagrams with everything
/// in place. The app decides none of it, and shows every word as plain text.
struct CanvasPage: Decodable, Equatable, Identifiable {
    /// Which putting-up of which version this is. It's put away by this name.
    let key: String
    /// This very drawing: another figure in a card is another one.
    let go: String
    let id: String
    let version: Int
    let kind, title, source, when: String
    let blocks: [CanvasBlock]
    let asks: [String]

    /// Nothing in it that this app can't draw. If there is, the Mac is never told it was drawn.
    var isWhole: Bool { blocks.allSatisfy(\.isKnown) }

    /// The small line at its end.
    var foot: String { [source.isEmpty ? "" : "From \(source)", when].filter { !$0.isEmpty }.joined(separator: ". ") }
}

struct CanvasItem: Decodable, Equatable {
    let name: String?
    let text: String
    let done: Bool?
}

struct CanvasCard: Decodable, Equatable {
    let panel, key, label, text, when: String
    /// Why its figures may be out of date.
    let old: String
    /// There was nothing to fill it with, and `text` says why.
    let none: Bool

    /// These two are several things in one line, so each gets its own.
    var lines: [String] {
        guard !none, panel == "news" || panel == "weather" && key == "week" else { return [text] }
        return text.components(separatedBy: "; ")
    }
}

/// One part of a document. The kinds are the Mac's (canvas.BLOCK_TYPES, and a section).
indirect enum CanvasBlock: Decodable, Equatable {
    case heading(String)
    case paragraph(String)
    case bullets([String])
    case steps([String])
    case numbered([CanvasItem])
    case checklist([CanvasItem])
    case table(header: [String], rows: [[String]])
    case card(CanvasCard)
    case diagram(CanvasDiagram)
    case section(title: String, blocks: [CanvasBlock])
    /// The Mac is newer than this app.
    case unknown(String)

    static let kinds = ["heading", "paragraph", "bullets", "steps", "numbered", "checklist", "table", "card", "diagram", "section"]

    private enum Keys: String, CodingKey { case type, text, items, header, rows, title, blocks }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self), kind = try c.decode(String.self, forKey: .type)
        switch kind {
        case "heading": self = .heading(try c.decode(String.self, forKey: .text))
        case "paragraph": self = .paragraph(try c.decode(String.self, forKey: .text))
        case "bullets": self = .bullets(try c.decode([String].self, forKey: .items))
        case "steps": self = .steps(try c.decode([String].self, forKey: .items))
        case "numbered": self = .numbered(try c.decode([CanvasItem].self, forKey: .items))
        case "checklist": self = .checklist(try c.decode([CanvasItem].self, forKey: .items))
        case "table": self = .table(header: try c.decode([String].self, forKey: .header), rows: try c.decode([[String]].self, forKey: .rows))
        case "card": self = .card(try CanvasCard(from: decoder))
        case "diagram": self = .diagram(try CanvasDiagram(from: decoder))
        case "section": self = .section(title: try c.decode(String.self, forKey: .title), blocks: try c.decode([CanvasBlock].self, forKey: .blocks))
        default: self = .unknown(kind)
        }
    }

    var isKnown: Bool {
        switch self {
        case .unknown: return false
        case .section(_, let blocks): return blocks.allSatisfy(\.isKnown)
        default: return true
        }
    }
}

/// One in the list of what's saved.
struct SavedDocument: Decodable, Equatable, Identifiable {
    let id, title, kind, by, when: String
    /// How many questions it waits on them to answer.
    let asks: Int
    let up: Bool

    var about: String {
        [kind == "briefing" ? "Morning briefing" : by == "job" ? "Made by a background job" : "", when,
         asks == 0 ? "" : asks == 1 ? "1 question for you" : "\(asks) questions for you", up ? "Up now" : ""]
            .filter { !$0.isEmpty }.joined(separator: ", ")
    }
}

// MARK: - what the Mac is asked (assistant/phone_screens.py)

extension BridgeClient {
    enum DocumentNow: Decodable, Equatable {
        case nothing
        /// The drawing this phone has is still right.
        case same
        case page(CanvasPage)

        private enum Keys: String, CodingKey { case up, same }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: Keys.self)
            if try !c.decode(Bool.self, forKey: .up) { self = .nothing } else if try c.decodeIfPresent(Bool.self, forKey: .same) == true {
                self = .same
            } else { self = .page(try CanvasPage(from: decoder)) }
        }
    }

    /// GET /document: what's up. `have` is the drawing this phone has.
    func document(have: String = "") async throws -> DocumentNow {
        try read(try await ask("GET", "/document", query: have.isEmpty ? [] : [("have", have)]))
    }

    /// POST /document: opens a saved one.
    func openDocument(_ id: String) async throws -> DocumentNow {
        try read(try await ask("POST", "/document", body: try JSONEncoder().encode(["how": "open", "id": id])))
    }

    /// It's on the glass.
    func drew(_ page: CanvasPage) async throws {
        _ = try await ask("POST", "/document", body: try JSONEncoder().encode(["how": "drawn", "key": page.key, "go": page.go]))
    }

    /// They put it away.
    func closedDocument(_ key: String) async throws {
        _ = try await ask("POST", "/document", body: try JSONEncoder().encode(["how": "closed", "key": key]))
    }

    /// GET /documents
    func documents() async throws -> [SavedDocument] {
        struct Got: Decodable { let documents: [SavedDocument] }
        let got: Got = try read(try await ask("GET", "/documents"))
        return got.documents
    }
}

// MARK: - drawing it

struct CanvasView: View {
    let page: CanvasPage
    let open: (SurfacePanel) -> Void

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if !page.isWhole {
                    Label("Part of this can't be shown here. The app is older than the assistant on your Mac.", systemImage: "exclamationmark.triangle")
                        .font(.subheadline).foregroundStyle(.secondary)
                }
                CanvasBlocks(blocks: page.blocks, open: open)
                if !page.asks.isEmpty { asks }
                Text(page.foot).font(.footnote).foregroundStyle(.secondary)
            }
            .textSelection(.enabled)
            .frame(maxWidth: ConversationView.widest, alignment: .leading)
            .frame(maxWidth: .infinity)
            .padding()
        }
        .id(page.id)                          // another document starts at its top; a new version stays where it is
        .accessibilityIdentifier("document")
    }

    private var asks: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Waiting for your answer").font(.headline).accessibilityAddTraits(.isHeader)
            ForEach(Array(page.asks.enumerated()), id: \.offset) { i, q in CanvasLine(mark: "\(i + 1).") { Text(q) } }
        }
        .padding(.leading, 12)
        .overlay(alignment: .leading) { Rectangle().fill(.orange).frame(width: 3) }
    }
}

struct CanvasBlocks: View {
    let blocks: [CanvasBlock]
    let open: (SurfacePanel) -> Void

    var body: some View { ForEach(Array(blocks.enumerated()), id: \.offset) { _, b in CanvasBlockView(block: b, open: open) } }
}

private struct CanvasBlockView: View {
    let block: CanvasBlock
    let open: (SurfacePanel) -> Void

    var body: some View {
        switch block {
        case .heading(let words): Text(words).font(.title3.weight(.semibold)).padding(.top, 4).accessibilityAddTraits(.isHeader)
        case .paragraph(let words): Text(words)
        case .bullets(let items): lines(items.map { ("\u{2022}", $0) })
        case .steps(let items): lines(items.enumerated().map { ("\($0 + 1).", $1) })
        case .numbered(let items):
            VStack(alignment: .leading, spacing: 6) {
                ForEach(Array(items.enumerated()), id: \.offset) { i, x in CanvasLine(mark: "\(i + 1).") { named(x) } }
            }
        case .checklist(let items):
            VStack(alignment: .leading, spacing: 8) { ForEach(Array(items.enumerated()), id: \.offset) { _, x in check(x) } }
        case .table(let header, let rows): CanvasTable(header: header, rows: rows)
        case .card(let card): CanvasCardView(card: card, open: open)
        case .diagram(let d): CanvasDiagramView(diagram: d)
        case .section(let title, let blocks):
            VStack(alignment: .leading, spacing: 10) {
                if !title.isEmpty { Text(title).font(.title3.weight(.semibold)).accessibilityAddTraits(.isHeader) }
                CanvasBlocks(blocks: blocks, open: open)
            }
            .padding(.top, 4)
        case .unknown: EmptyView()
        }
    }

    private func lines(_ items: [(mark: String, words: String)]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(items.enumerated()), id: \.offset) { _, x in CanvasLine(mark: x.mark) { Text(x.words) } }
        }
    }

    private func named(_ x: CanvasItem) -> Text {
        let name = x.name ?? ""
        return Text(name).bold() + Text((name.isEmpty || x.text.isEmpty ? "" : " ") + x.text)
    }

    private func check(_ x: CanvasItem) -> some View {
        let done = x.done == true
        return HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: done ? "checkmark.circle.fill" : "circle").foregroundStyle(done ? Color.accentColor : .secondary)
            Text(x.text).foregroundStyle(done ? .secondary : .primary)
        }
        .accessibilityElement()
        .accessibilityLabel("\(done ? "Done" : "Not done"): \(x.text)")
    }
}

/// A line with its dot or number in front.
struct CanvasLine<Words: View>: View {
    let mark: String
    @ViewBuilder let words: Words

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(mark).foregroundStyle(.secondary).monospacedDigit()
            words
        }
        .accessibilityElement(children: .combine)
    }
}

/// A card's figures. Its panel is a tap away.
struct CanvasCardView: View {
    let card: CanvasCard
    let open: (SurfacePanel) -> Void

    var body: some View {
        if let panel = SurfacePanel(rawValue: card.panel) {
            Button { open(panel) } label: { words }.buttonStyle(.plain).accessibilityHint("Opens \(panel.name)")
        } else { words }
    }

    private var words: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(card.label).font(.subheadline.weight(.semibold)).foregroundStyle(.secondary)
            ForEach(Array(card.lines.enumerated()), id: \.offset) { _, line in
                if card.lines.count > 1 { CanvasLine(mark: "\u{2022}") { Text(line) } } else { Text(line).foregroundStyle(card.none ? .secondary : .primary) }
            }
            if !card.old.isEmpty { OldLine(words: "Out of date: \(card.old)") }
            if !card.when.isEmpty { Text(card.when).font(.footnote).foregroundStyle(.secondary) }
        }
        .multilineTextAlignment(.leading)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 14))
        .contentShape(RoundedRectangle(cornerRadius: 14))
    }
}

/// Why something may be out of date.
struct OldLine: View {
    let words: String

    var body: some View {
        Label { Text(words) } icon: { Image(systemName: "clock.badge.exclamationmark").foregroundStyle(.orange) }.font(.footnote)
    }
}
