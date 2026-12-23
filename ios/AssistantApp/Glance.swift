// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// What's worth a look right now: a few tiles, in the order the Mac puts them
/// and in its words (assistant/phone_home.py).
struct Glance: Decodable, Equatable {
    struct Tile: Decodable, Equatable {
        struct Open: Decodable, Equatable {
            /// One of the app's screens, or "document".
            let what: String
            let id: String?
        }
        let kind, title, text: String
        let open: Open?
    }

    let mark: String
    let tiles: [Tile]
}

extension BridgeClient {
    /// GET /home. Nil when it's still what they `have`.
    func home(have: String?) async throws -> Glance? {
        struct Mark: Decodable { let same: Bool? }
        let data = try await ask("GET", "/home", query: have.map { [("have", $0)] } ?? [])
        let mark: Mark = try read(data)
        return mark.same == true ? nil : try read(data) as Glance
    }
}

struct GlanceTile: View {
    let tile: Glance.Tile
    /// Nil when there's nothing behind it.
    let open: (() -> Void)?
    @ScaledMetric private var wide: CGFloat = 24

    var body: some View {
        if let open {
            Button(action: open) { words(more: true) }.buttonStyle(.plain).accessibilityIdentifier("tile-\(tile.kind)")
        } else {
            words(more: false).accessibilityElement(children: .combine).accessibilityIdentifier("tile-\(tile.kind)")
        }
    }

    private func words(more: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Image(systemName: GlanceTile.pictures[tile.kind] ?? "circle").foregroundStyle(.tint).frame(width: wide).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(tile.title).font(.subheadline.weight(.semibold))
                if !tile.text.isEmpty { Text(tile.text).font(.footnote).foregroundStyle(.secondary) }
            }
            .multilineTextAlignment(.leading)
            .lineLimit(4)
            Spacer(minLength: 0)
            if more { Image(systemName: "chevron.right").font(.footnote).foregroundStyle(.secondary).accessibilityHidden(true) }
        }
        .padding(14)
        .frame(maxWidth: .infinity, minHeight: 60, alignment: .leading)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 16))
        .contentShape(Rectangle())
    }

    static let pictures = ["up": "doc.text.fill", "questions": "questionmark.bubble", "briefing": "sun.max", "messages": "envelope",
                           "reminder": "bell", "jobs": "clock.arrow.circlepath", "weather": "cloud.sun", "scores": "sportscourt", "plan": "gauge"]
}
