// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// How full the Claude plan is, one meter at a time.
struct UsageDashboard: View {
    let page: PanelPage

    /// "41% used, starts again Friday" as its number and the rest.
    static func parts(_ text: String) -> (number: String, rest: String) {
        guard let i = text.firstIndex(of: "%") else { return ("", text) }
        return (String(text[...i]), text[text.index(after: i)...].trimmingCharacters(in: CharacterSet(charactersIn: " ,")))
    }

    var body: some View {
        PanelRoom(page: page) {
            ForEach(Array(page.sections.flatMap(\.rows).enumerated()), id: \.offset) { _, row in
                let said = UsageDashboard.parts(row.text)
                VStack(alignment: .leading, spacing: 6) {
                    Text(row.name).font(.subheadline.weight(.semibold))
                    if !said.number.isEmpty { Text(said.number).font(.system(.largeTitle, design: .rounded).weight(.semibold)).monospacedDigit() }
                    if let full = row.full { FullBar(full: full) }
                    Text(said.rest).font(.subheadline).foregroundStyle(.secondary)
                }
                .padding()
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 16))
                .accessibilityElement(children: .combine)
            }
        }
    }
}
