// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// Pictures the assistant found and put up. They come from the Mac, which has
/// checked them and made them small; the sites they're from are never asked.
/// Kept in memory only, for as long as they're up. A title is the site's own
/// words, so it's shown as plain words.
struct PictureSet: Equatable {
    struct Picture: Decodable, Equatable, Identifiable {
        let id: String
        let title: String?
        let site: String?

        var words: String { [title, site].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: "\n") }
    }

    let key: String
    /// What was looked for.
    let words: String
    let shown: [Picture]
    /// By id. Whatever is up has all of its own.
    var small: [String: UIImage] = [:]
}

extension BridgeClient {
    /// GET /pictures: what's put up, without the pictures themselves. Nil when nothing is.
    func pictures() async throws -> PictureSet? {
        struct Got: Decodable { let up: Bool; let key: String?, words: String?, shown: [PictureSet.Picture]? }
        let got: Got = try read(try await ask("GET", "/pictures"))
        guard got.up else { return nil }
        guard let key = got.key, let shown = got.shown else { throw DoorError.trouble }
        return PictureSet(key: key, words: got.words ?? "", shown: shown)
    }

    /// GET /picture. Nil once the Mac has let it go.
    func picture(_ id: String, small: Bool) async throws -> UIImage? {
        do {
            let data = try await ask("GET", "/picture", query: [("id", id)] + (small ? [("small", "1")] : []), timeout: 20)
            guard let image = UIImage(data: data) else { throw DoorError.trouble }
            return await image.byPreparingForDisplay() ?? image
        } catch DoorError.notHere { return nil }
    }

    /// What's put up, with every small picture there, so that nothing is said to
    /// be up while it's still coming. One the Mac has let go of is left out.
    func picturesToShow() async throws -> PictureSet? {
        guard let up = try await pictures() else { return nil }
        let small = try await withThrowingTaskGroup(of: (String, UIImage?).self) { group in
            for p in up.shown { group.addTask { (p.id, try await picture(p.id, small: true)) } }
            var got: [String: UIImage] = [:]
            for try await (id, image) in group { got[id] = image }
            return got
        }
        let shown = up.shown.filter { small[$0.id] != nil }
        return shown.isEmpty ? nil : PictureSet(key: up.key, words: up.words, shown: shown, small: small)
    }

    /// POST /pictures: put away.
    func closedPictures(_ key: String) async throws {
        _ = try await ask("POST", "/pictures", body: try JSONEncoder().encode(["key": key]))
    }
}

/// All of them small, and one at a time large.
struct PicturesView: View {
    let set: PictureSet
    /// The sharp one, by id.
    let full: (String) async -> UIImage?

    @State private var one: String?

    var body: some View {
        if one != nil {
            VStack(spacing: 0) {
                if set.shown.count > 1 {
                    Button { one = nil } label: { Label("All of them", systemImage: "square.grid.2x2").frame(minHeight: 44) }
                        .accessibilityIdentifier("allPictures")
                }
                TabView(selection: Binding(get: { one ?? "" }, set: { one = $0 })) {
                    ForEach(set.shown) { p in large(p).tag(p.id) }
                }
                .tabViewStyle(.page(indexDisplayMode: set.shown.count > 1 ? .always : .never))
            }
            .onChangeValue(of: set.shown.map(\.id)) { if !$0.contains(one ?? "") { one = nil } }
        } else {
            ScrollView {
                LazyVGrid(columns: set.shown.count == 1 ? [GridItem()] : [GridItem(.adaptive(minimum: 150), spacing: 12, alignment: .top)], spacing: 16) {
                    ForEach(set.shown) { p in
                        Button { one = p.id } label: {
                            VStack(alignment: .leading, spacing: 6) {
                                picture(p).clipShape(RoundedRectangle(cornerRadius: 10))
                                VStack(alignment: .leading, spacing: 2) {
                                    if let title = p.title, !title.isEmpty { Text(title).lineLimit(2) }
                                    if let site = p.site, !site.isEmpty { Text(site).lineLimit(1).foregroundStyle(.secondary) }
                                }
                                .font(.caption).multilineTextAlignment(.leading)
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(p.words.isEmpty ? "Picture" : p.words)
                        .accessibilityAddTraits([.isButton, .isImage])
                    }
                }
                .padding()
            }
            .accessibilityIdentifier("pictures")
        }
    }

    private func picture(_ p: PictureSet.Picture) -> some View {
        Image(uiImage: set.small[p.id] ?? UIImage()).resizable().scaledToFit().frame(maxWidth: .infinity)
    }

    private func large(_ p: PictureSet.Picture) -> some View {
        VStack(spacing: 8) {
            SharpPicture(small: set.small[p.id] ?? UIImage()) { await full(p.id) }
            Text(p.words).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center).lineLimit(4).padding(.horizontal)
        }
        .padding(.bottom, 44)                 // clear of the dots
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(p.words.isEmpty ? "Picture" : p.words)
        .accessibilityAddTraits(.isImage)
    }
}

/// The small one until the sharp one is there. Two fingers bring it closer.
private struct SharpPicture: View {
    let small: UIImage
    let full: () async -> UIImage?
    @State private var sharp: UIImage?

    var body: some View {
        ZoomingPicture(image: sharp ?? small).task { if sharp == nil { sharp = await full() } }
    }
}

private struct ZoomingPicture: UIViewRepresentable {
    let image: UIImage

    final class Room: UIScrollView, UIScrollViewDelegate {
        let picture = UIImageView()
        private var fits = CGSize.zero

        init() {
            super.init(frame: .zero)
            delegate = self
            (minimumZoomScale, maximumZoomScale) = (1, 5)
            (showsHorizontalScrollIndicator, showsVerticalScrollIndicator) = (false, false)
            picture.contentMode = .scaleAspectFit
            addSubview(picture)
        }

        required init?(coder: NSCoder) { fatalError("not from a storyboard") }

        override func layoutSubviews() {
            super.layoutSubviews()
            guard bounds.size != fits else { return }
            fits = bounds.size
            zoomScale = 1
            picture.frame = CGRect(origin: .zero, size: fits)
            contentSize = fits
        }

        func viewForZooming(in scrollView: UIScrollView) -> UIView? { picture }
    }

    func makeUIView(context: Context) -> Room { Room() }
    func updateUIView(_ room: Room, context: Context) { room.picture.image = image }
}
