// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// Background jobs: what's still going, and what ended in the last day. The
/// words are the Mac's; the picture says the same at a glance.
struct JobDetailView: View {
    let page: PanelPage

    static let going: Set<String> = ["running", "waiting", "paused"]

    struct Part: Equatable { let title: String; let rows: [PanelPage.Row] }

    /// Those still to be finished, and the rest, each in the Mac's order.
    static func parts(_ page: PanelPage) -> [Part] {
        let all = page.sections.flatMap(\.rows)
        return [Part(title: "Still going", rows: all.filter { going.contains($0.state ?? "") }),
                Part(title: "Ended", rows: all.filter { !going.contains($0.state ?? "") })].filter { !$0.rows.isEmpty }
    }

    var body: some View {
        PanelRoom(page: page) {
            ForEach(JobDetailView.parts(page), id: \.title) { part in
                VStack(alignment: .leading, spacing: 0) {
                    Text(part.title).font(.headline).accessibilityAddTraits(.isHeader)
                    ForEach(Array(part.rows.enumerated()), id: \.offset) { i, row in
                        if i > 0 { Divider() }
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            StateMark(state: row.state ?? "")
                            PanelRow(row: row)
                        }
                    }
                }
            }
        }
    }
}

private struct StateMark: View {
    let state: String
    @ScaledMetric private var wide: CGFloat = 22

    var body: some View {
        let (picture, color) = look
        Image(systemName: picture).foregroundStyle(color).frame(width: wide).accessibilityHidden(true)
    }

    private var look: (String, Color) {
        switch state {
        case "running": return ("circle.dotted", .accentColor)
        case "waiting": return ("clock", .secondary)
        case "paused": return ("pause.circle", .orange)
        case "done": return ("checkmark.circle.fill", .green)
        case "blocked": return ("hand.raised", .orange)
        case "failed": return ("exclamationmark.circle", .red)
        default: return ("xmark.circle", .secondary)
        }
    }
}
