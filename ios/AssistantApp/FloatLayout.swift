// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// Where the conversation, what's up and the ways to say something go, so that
/// none of them is ever over another:
///
///   nothing up      what was said, over the bottom part
///   something up    it takes the place of what was said. On a screen wide
///                   enough it's beside the conversation instead
///
/// The bottom part is as tall as it needs to be, and the rest gets what's left.
/// It's the same view through all of it, so a finger on the talk button or a
/// half-typed message doesn't notice when something comes up.
struct FloatStack: Layout {
    enum Role { case said, up, bottom }
    struct RoleKey: LayoutValueKey { static let defaultValue = Role.said }

    /// From this width on there's room for both.
    static let wide: CGFloat = 800

    /// The conversation's width, with something up beside it.
    static func column(_ width: CGFloat) -> CGFloat { (width * 0.42).rounded() }

    struct Places: Equatable { var said, up, bottom: CGRect }

    /// `bottom`: how tall the bottom part wants to be at a width.
    static func places(in size: CGSize, isUp: Bool, bottom: (CGFloat) -> CGFloat) -> Places {
        let beside = isUp && size.width >= wide, column = beside ? column(size.width) : size.width
        let low = min(bottom(column), size.height), above = CGRect(x: 0, y: 0, width: column, height: size.height - low)
        return Places(said: above, up: beside ? CGRect(x: column, y: 0, width: size.width - column, height: size.height) : above,
                      bottom: CGRect(x: 0, y: size.height - low, width: column, height: low))
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize { proposal.replacingUnspecifiedDimensions() }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let places = FloatStack.places(in: bounds.size, isUp: subviews.contains { $0[RoleKey.self] == .up }) { width in
            subviews.filter { $0[RoleKey.self] == .bottom }.map { $0.sizeThatFits(ProposedViewSize(width: width, height: bounds.height)).height }.max() ?? 0
        }
        for v in subviews {
            let r: CGRect
            switch v[RoleKey.self] {
            case .said: r = places.said
            case .up: r = places.up
            case .bottom: r = places.bottom
            }
            v.place(at: CGPoint(x: bounds.minX + r.minX, y: bounds.minY + r.minY), proposal: ProposedViewSize(r.size))
        }
    }
}

extension View {
    func floats(_ role: FloatStack.Role) -> some View { layoutValue(key: FloatStack.RoleKey.self, value: role) }
}

/// The last answer's words, while what's up is where the conversation was.
struct LastWords: View {
    let words: String?
    let isOn: Bool
    @State private var whole = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            if isOn, words == nil { ProgressView().accessibilityLabel("Working on it") }
            if let words {
                Text(words).font(.subheadline).lineLimit(whole ? 12 : 3)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
                    .onTapGesture { whole.toggle() }
                    .accessibilityIdentifier("lastWords")
            }
        }
        .onChangeValue(of: words) { _ in whole = false }
    }
}
