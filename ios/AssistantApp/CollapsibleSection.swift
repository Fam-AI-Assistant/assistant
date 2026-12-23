// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// A part of a screen under a title that folds it away. Whoever shows it keeps
/// whether it's folded.
struct CollapsibleSection<Content: View>: View {
    let title: String
    let folded: Bool
    let fold: () -> Void
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if !title.isEmpty {
                Button(action: fold) {
                    HStack {
                        Text(title).font(.headline)
                        Spacer()
                        Image(systemName: "chevron.down").font(.subheadline.weight(.semibold)).foregroundStyle(.secondary)
                            .rotationEffect(.degrees(folded ? -90 : 0))
                    }
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(.isHeader)
                .accessibilityValue(folded ? "Folded" : "Open")
            }
            if !folded || title.isEmpty { content }
        }
    }
}
