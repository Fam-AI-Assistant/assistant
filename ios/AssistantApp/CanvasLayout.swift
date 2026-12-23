// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI
import UIKit

/// A document's table. Its columns share the room there is by how much each has
/// to say; where even the longest words don't fit side by side, each row is a
/// small list instead. Nothing has to be scrolled sideways.
struct CanvasTable: View {
    let header: [String]
    let rows: [[String]]
    @Environment(\.dynamicTypeSize) private var textSize

    static let gap: CGFloat = 12

    var body: some View {
        let least = CanvasTable.least(header: header, rows: rows, size: textSize)
        ViewThatFits(in: .horizontal) {
            CanvasColumns(least: least) {
                ForEach(Array(header.enumerated()), id: \.offset) { _, words in cell(words).font(.subheadline.weight(.semibold)).accessibilityHidden(true) }
                ForEach(Array(rows.enumerated()), id: \.offset) { r, row in
                    ForEach(header.indices, id: \.self) { c in
                        cell(CanvasTable.at(row, c)).font(.subheadline).accessibilityLabel("\(header[c]): \(CanvasTable.at(row, c))")
                            .overlay(alignment: .top) { Divider() }
                    }
                    .id(r)
                }
            }
            stacked
        }
    }

    static func at(_ row: [String], _ column: Int) -> String { row.indices.contains(column) ? row[column] : "" }

    private func cell(_ words: String) -> some View {
        Text(words).padding(.vertical, 7).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var stacked: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(header.indices, id: \.self) { c in
                        if !CanvasTable.at(row, c).isEmpty {
                            (Text(header[c] + ": ").foregroundColor(.secondary) + Text(CanvasTable.at(row, c))).font(.subheadline)
                        }
                    }
                }
                Divider()
            }
        }
    }

    /// How narrow each column may get: its longest word.
    static func least(header: [String], rows: [[String]], size: DynamicTypeSize) -> [CGFloat] {
        let traits = UITraitCollection(preferredContentSizeCategory: UIContentSizeCategory(size))
        let plain = UIFont.preferredFont(forTextStyle: .subheadline, compatibleWith: traits)
        let bold = UIFont.systemFont(ofSize: plain.pointSize, weight: .semibold)
        func longest(_ words: String, _ font: UIFont) -> CGFloat {
            words.split(separator: " ").map { (String($0) as NSString).size(withAttributes: [.font: font]).width }.max() ?? 0
        }
        return header.indices.map { c in
            ceil(rows.map { longest(at($0, c), plain) }.reduce(longest(header[c], bold), max)) + 1
        }
    }

    /// Each column's width: what it would like if there's room for all, else
    /// its least and a share of what's left by how much more it wants.
    static func widths(least: [CGFloat], like: [CGFloat], room: CGFloat) -> [CGFloat] {
        guard !least.isEmpty else { return [] }
        let like = zip(least, like).map { max($0, $1) }, all = like.reduce(0, +)
        if all <= room { return like.map { $0 + (room - all) / CGFloat(like.count) } }
        let spare = max(0, room - least.reduce(0, +)), wants = zip(least, like).map { $1 - $0 }, wanted = wants.reduce(0, +)
        return wanted > 0 ? zip(least, wants).map { $0 + spare * $1 / wanted } : least
    }
}

/// The cells, a row at a time, each row as tall as its tallest.
struct CanvasColumns: Layout {
    let least: [CGFloat]

    private var gaps: CGFloat { CanvasTable.gap * CGFloat(max(0, least.count - 1)) }

    private func columns(_ width: CGFloat, _ cells: Subviews) -> [CGFloat] {
        let n = least.count
        let like = (0..<n).map { c in stride(from: c, to: cells.count, by: n).map { cells[$0].sizeThatFits(.unspecified).width }.max() ?? 0 }
        return CanvasTable.widths(least: least, like: like, room: width - gaps)
    }

    private func heights(_ widths: [CGFloat], _ cells: Subviews) -> [CGFloat] {
        stride(from: 0, to: cells.count, by: widths.count).map { first in
            widths.indices.compactMap { c in
                first + c < cells.count ? cells[first + c].sizeThatFits(ProposedViewSize(width: widths[c], height: nil)).height : nil
            }.max() ?? 0
        }
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        guard !least.isEmpty else { return .zero }
        // Asked how wide it would like to be, it says how narrow it can be: that's what ViewThatFits goes by.
        let narrowest = least.reduce(0, +) + gaps, width = max(narrowest, proposal.width.map { $0.isFinite ? $0 : narrowest } ?? narrowest)
        return CGSize(width: width, height: heights(columns(width, subviews), subviews).reduce(0, +))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard !least.isEmpty else { return }
        let widths = columns(bounds.width, subviews), heights = heights(widths, subviews)
        var y = bounds.minY
        for (row, height) in heights.enumerated() {
            var x = bounds.minX
            for c in widths.indices where row * widths.count + c < subviews.count {
                subviews[row * widths.count + c].place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(width: widths[c], height: height))
                x += widths[c] + CanvasTable.gap
            }
            y += height
        }
    }
}
