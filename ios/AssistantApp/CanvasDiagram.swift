// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// A diagram, laid out by the Mac for a narrow screen and a wide one
/// (assistant/canvas_draw.py). This only puts ink where it says.
struct CanvasDiagram: Decodable, Equatable {
    struct Picture: Decodable, Equatable {
        struct Band: Decodable, Equatable { let title: String, x, y: Double }
        struct Box: Decodable, Equatable {
            let x, y, w, h: Double
            let lines, note: [String]
            let tone: String
        }
        struct Arrow: Decodable, Equatable {
            /// From its tail to its head.
            let points: [[Double]]
            let label: String
            let x, y: Double

            var way: [CGPoint] { points.filter { $0.count == 2 }.map { CGPoint(x: $0[0], y: $0[1]) } }
        }
        let width, height: Double
        let bands: [Band]
        let boxes: [Box]
        let arrows: [Arrow]
        /// Connections that couldn't be drawn, in words.
        let also: [String]
    }

    let narrow, wide: Picture
    /// Every connection in words.
    let words: [String]
}

extension CanvasDiagram.Picture.Box {
    static let line = 18.0, noteLine = 16.0

    /// The middle of each line of its words, and of its note's.
    var places: (lines: [CGPoint], note: [CGPoint]) {
        let top = y + (h - Self.line * Double(lines.count) - Self.noteLine * Double(note.count)) / 2, under = top + Self.line * Double(lines.count)
        return (lines.indices.map { CGPoint(x: x + w / 2, y: top + Self.line * (Double($0) + 0.5)) },
                note.indices.map { CGPoint(x: x + w / 2, y: under + Self.noteLine * (Double($0) + 0.5)) })
    }
}

struct CanvasDiagramView: View {
    let diagram: CanvasDiagram
    @Environment(\.dynamicTypeSize) private var textSize

    /// From here there's room for the wide one at a size that can be read.
    static let wideFrom: CGFloat = 620

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ViewThatFits(in: .horizontal) {
                Drawn(picture: diagram.wide).frame(minWidth: CanvasDiagramView.wideFrom, idealWidth: CanvasDiagramView.wideFrom, maxWidth: 900)
                Drawn(picture: diagram.narrow).frame(maxWidth: 480)
            }
            .accessibilityElement()
            .accessibilityLabel("A diagram")
            .accessibilityValue(words)
            // The picture doesn't grow with the text, so with large text it's all said as well.
            let said = textSize.isAccessibilitySize ? diagram.words : diagram.narrow.also
            ForEach(Array(said.enumerated()), id: \.offset) { _, line in CanvasLine(mark: "\u{2022}") { Text(line) }.font(.subheadline) }
        }
    }

    private var words: String {
        let boxes = diagram.narrow.boxes.map { ($0.lines + $0.note).joined(separator: " ") }
        return (boxes + diagram.words).joined(separator: ". ")
    }

    private struct Drawn: View {
        let picture: CanvasDiagram.Picture

        var body: some View {
            Canvas { ink, size in
                ink.scaleBy(x: size.width / picture.width, y: size.width / picture.width)
                for a in picture.arrows { arrow(a, &ink) }
                for a in picture.arrows where !a.label.isEmpty {
                    backed(Text(a.label).font(.system(size: 12)), at: CGPoint(x: a.x, y: a.y + 3), .bottom, &ink)
                }
                for b in picture.bands { backed(Text(b.title).font(.system(size: 12, weight: .semibold)), at: CGPoint(x: b.x, y: b.y), .topLeading, &ink) }
                for b in picture.boxes { box(b, &ink) }
            }
            .aspectRatio(max(picture.width, 1) / max(picture.height, 1), contentMode: .fit)
        }

        private func arrow(_ a: CanvasDiagram.Picture.Arrow, _ ink: inout GraphicsContext) {
            let way = a.way
            guard way.count > 1, let tip = way.last else { return }
            var line = Path()
            line.addLines(way)
            ink.stroke(line, with: .color(.accentColor.opacity(0.8)), lineWidth: 1.5)
            let up: Double = tip.y < way[way.count - 2].y ? -1 : 1           // the way its last stretch goes
            var head = Path()
            head.addLines([tip, CGPoint(x: tip.x - 4, y: tip.y - 7 * up), CGPoint(x: tip.x + 4, y: tip.y - 7 * up)])
            head.closeSubpath()
            ink.fill(head, with: .color(.accentColor))
        }

        /// Words with the page's own color behind them, so no line runs through.
        private func backed(_ words: Text, at p: CGPoint, _ anchor: UnitPoint, _ ink: inout GraphicsContext) {
            let drawn = ink.resolve(words), size = drawn.measure(in: CGSize(width: picture.width, height: 40))
            let there = CGRect(x: p.x - size.width * anchor.x, y: p.y - size.height * anchor.y, width: size.width, height: size.height)
            ink.fill(Path(there.insetBy(dx: -2, dy: 0)), with: .color(Color(.systemBackground)))
            ink.draw(drawn, in: there)
        }

        private func box(_ b: CanvasDiagram.Picture.Box, _ ink: inout GraphicsContext) {
            let shape = Path(roundedRect: CGRect(x: b.x, y: b.y, width: b.w, height: b.h), cornerRadius: 8)
            let edge: Color
            switch b.tone {
            case "good": edge = .green
            case "warn": edge = .orange
            case "alert": edge = .red
            case "key": edge = .accentColor
            default: edge = Color(.systemGray2)
            }
            ink.fill(shape, with: .color(Color(.secondarySystemBackground)))
            if b.tone == "key" { ink.fill(shape, with: .color(.accentColor.opacity(0.25))) }
            ink.stroke(shape, with: .color(edge), lineWidth: b.tone == "plain" ? 1 : 2)
            let at = b.places
            for (words, p) in zip(b.lines, at.lines) { ink.draw(Text(words).font(.system(size: 14)), at: p) }
            for (words, p) in zip(b.note, at.note) { ink.draw(Text(words).font(.system(size: 12)).foregroundColor(.secondary), at: p) }
        }
    }
}
