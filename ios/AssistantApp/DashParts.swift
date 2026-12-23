// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// One row of a panel: what it is, what it says, and at the side when it's from
/// or which way it moved.
struct PanelRow: View {
    let row: PanelPage.Row

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Text(row.name).font(.subheadline.weight(.semibold))
                Spacer(minLength: 8)
                if let move = row.move { MoveMark(move: move) }
                if let when = row.when { Text(when).font(.footnote).foregroundStyle(.secondary) }
            }
            Text(row.text).fixedSize(horizontal: false, vertical: true)
            if let full = row.full { FullBar(full: full) }
        }
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}

/// The row's words say which way it went, so this is only for the eye.
struct MoveMark: View {
    let move: String

    var body: some View {
        switch move {
        case "up": Image(systemName: "arrow.up.right").foregroundStyle(.green).accessibilityHidden(true)
        case "down": Image(systemName: "arrow.down.right").foregroundStyle(.red).accessibilityHidden(true)
        default: Image(systemName: "arrow.right").foregroundStyle(.secondary).accessibilityHidden(true)
        }
    }
}

/// How much of something is used up.
struct FullBar: View {
    let full: Double

    static let nearly = 0.9

    var body: some View {
        ProgressView(value: min(1, max(0, full))).tint(full >= FullBar.nearly ? .orange : .accentColor).accessibilityHidden(true)
    }
}
