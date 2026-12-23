// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// One of the app's screens as the Mac lays it out: rows of plain words from
/// what it has already fetched (assistant/dashboards.py and phone_home.py), all
/// in one shape. The assistant reads the same rows.
struct PanelPage: Decodable, Equatable {
    struct Row: Decodable, Equatable {
        let name, text: String
        let when: String?
        /// "up", "down" or "flat". The words say it too.
        let move: String?
        /// How full, from 0 to 1.
        let full: Double?
        /// How a background job is doing: running, waiting, paused, done, blocked, failed or cancelled.
        var state: String?
    }
    struct Section: Decodable, Equatable {
        let title: String
        let rows: [Row]
    }

    let panel, title, when: String
    /// Why it may be out of date.
    let old: String
    /// Why there's nothing in it.
    let none: String
    let note: String
    let sections: [Section]
}

extension BridgeClient {
    /// GET /panel
    func panel(_ which: SurfacePanel) async throws -> PanelPage {
        try read(try await ask("GET", "/panel", query: [("which", which.rawValue)]))
    }
}

struct PanelView: View {
    let page: PanelPage
    let folded: Set<String>
    let fold: (String) -> Void

    var body: some View {
        PanelRoom(page: page) {
            ForEach(Array(page.sections.enumerated()), id: \.offset) { _, s in
                let name = "\(page.panel) \(s.title)"
                CollapsibleSection(title: s.title, folded: folded.contains(name), fold: { fold(name) }) {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(s.rows.enumerated()), id: \.offset) { i, row in
                            if i > 0 { Divider() }
                            PanelRow(row: row)
                        }
                    }
                }
            }
        }
    }
}

/// What's round any of them: when it's from, and what the Mac says of the whole.
struct PanelRoom<Rows: View>: View {
    let page: PanelPage
    @ViewBuilder let rows: () -> Rows

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if !page.when.isEmpty { Text(page.when).font(.footnote).foregroundStyle(.secondary) }
                if !page.old.isEmpty { OldLine(words: page.old) }
                if !page.none.isEmpty { Text(page.none).foregroundStyle(.secondary) }
                rows()
                if !page.note.isEmpty { Text(page.note).font(.footnote).foregroundStyle(.secondary) }
            }
            .textSelection(.enabled)
            .frame(maxWidth: ConversationView.widest, alignment: .leading)
            .frame(maxWidth: .infinity)
            .padding()
        }
        .accessibilityIdentifier("panel")
    }
}

/// What's saved, and a tap opens one.
struct DocumentsView: View {
    let saved: [SavedDocument]
    let opening: String?
    let open: (String) -> Void

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                if saved.isEmpty { Text("Nothing is saved yet. Ask for a list or a plan, and it's kept here.").foregroundStyle(.secondary) }
                ForEach(saved) { d in
                    Button { open(d.id) } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(d.title).font(.body.weight(.medium))
                                Text(d.about).font(.footnote).foregroundStyle(.secondary)
                            }
                            .multilineTextAlignment(.leading)
                            Spacer()
                            if opening == d.id { ProgressView() } else { Image(systemName: "chevron.right").foregroundStyle(.secondary) }
                        }
                        .padding(.vertical, 10)
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    Divider()
                }
            }
            .frame(maxWidth: ConversationView.widest, alignment: .leading)
            .frame(maxWidth: .infinity)
            .padding()
        }
        .accessibilityIdentifier("documents")
    }
}
