// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import PhotosUI
import SwiftUI
import UIKit

/// Showing the assistant something: a photo, taken now or picked, and a
/// question about it if there is one.

/// Makes a photo ready to go: one picture, the right way up, no bigger than is
/// any use. What the camera wrote in with it, where it was taken included,
/// stays behind.
enum ShowMePhoto {
    static let side: CGFloat = 1600
    static let quality: CGFloat = 0.8
    /// As much as the Mac takes (assistant/phone_turns.py).
    static let most = 3_500_000

    /// Its size here: its long side cut down to `side`, and never made bigger.
    static func size(_ was: CGSize) -> CGSize {
        let long = max(was.width, was.height)
        guard long > side else { return was }
        return CGSize(width: max(1, (was.width * side / long).rounded()), height: max(1, (was.height * side / long).rounded()))
    }

    static func jpeg(_ image: UIImage) -> Data? {
        let shape = UIGraphicsImageRendererFormat()
        (shape.scale, shape.opaque) = (1, true)
        let size = size(CGSize(width: image.size.width * image.scale, height: image.size.height * image.scale))
        guard size.width >= 1, size.height >= 1 else { return nil }
        let drawn = UIGraphicsImageRenderer(size: size, format: shape).image { c in
            UIColor.white.setFill()                                        // what shows through a see-through picture
            c.fill(CGRect(origin: .zero, size: size))
            image.draw(in: CGRect(origin: .zero, size: size))
        }
        return drawn.jpegData(compressionQuality: quality).flatMap { $0.count <= most ? $0 : nil }
    }

    /// From a file, without ever having all of a huge one in memory.
    static func jpeg(_ file: Data) -> Data? {
        let how: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
                                    kCGImageSourceThumbnailMaxPixelSize: side]
        guard let source = CGImageSourceCreateWithData(file as CFData, nil),
              let small = CGImageSourceCreateThumbnailAtIndex(source, 0, how as CFDictionary) else { return nil }
        return jpeg(UIImage(cgImage: small))
    }
}

enum ShowMeWay { case camera, library }

/// The button beside the message field.
struct ShowMeButton: View {
    @Binding var way: ShowMeWay?

    var body: some View {
        Menu {
            if UIImagePickerController.isSourceTypeAvailable(.camera) {
                Button { way = .camera } label: { Label("Take a photo", systemImage: "camera") }
            }
            Button { way = .library } label: { Label("Choose a photo", systemImage: "photo.on.rectangle") }
        } label: { Image(systemName: "camera").font(.title3).frame(width: 44, height: 44).dynamicTypeSize(...DynamicTypeSize.accessibility1) }
        .accessibilityLabel("Show a photo")
        .accessibilityIdentifier("showMe")
    }
}

/// What the button brings up. It's put on something that stays, so a question
/// coming up meanwhile doesn't take the photo away. `cover` hears when any of
/// it is over the app.
struct ShowMeSheets: ViewModifier {
    @Binding var way: ShowMeWay?
    /// A question of its own that came up meanwhile, and is under all this.
    let asking: String?
    let send: (Data, String) -> Void
    let cover: (Bool) -> Void

    private enum Sheet: Identifiable {
        case camera
        case composer(Data)
        var id: Bool { if case .camera = self { return true } else { return false } }
    }

    @State private var sheet: Sheet?
    @State private var picking = false
    @State private var picked: PhotosPickerItem?
    @State private var trouble: String?

    func body(content: Content) -> some View {
        content
            .onChangeValue(of: way) { asked in
                switch asked {
                case .camera: Task { await camera() }
                case .library: picking = true
                case nil: break
                }
                way = nil
            }
            .photosPicker(isPresented: $picking, selection: $picked, matching: .images)
            .onChangeValue(of: picked) { item in if let item { Task { await get(item) } } }
            .sheet(item: $sheet) { now in
                switch now {
                case .camera:
                    CameraPicker { image in take(image.map { ShowMePhoto.jpeg($0) }) }.ignoresSafeArea()
                case .composer(let photo):
                    ShowMeComposer(photo: photo, asking: asking) { words in
                        sheet = nil
                        send(photo, words)
                    } cancel: { sheet = nil }
                }
            }
            .alert("The photo wasn't sent", isPresented: Binding(get: { trouble != nil }, set: { if !$0 { trouble = nil } }), presenting: trouble) { _ in
                Button("OK", role: .cancel) {}
            } message: { Text($0) }
            .onChangeValue(of: sheet != nil || picking) { cover($0) }
    }

    private func camera() async {
        guard await AVCaptureDevice.requestAccess(for: .video) else {
            trouble = "This app may not use the camera. Allow it in the phone's Settings, under this app."
            return
        }
        sheet = .camera
    }

    private func get(_ item: PhotosPickerItem) async {
        picked = nil
        let file = try? await item.loadTransferable(type: Data.self)
        let photo = await Task.detached { file.flatMap { ShowMePhoto.jpeg($0) } }.value
        take(.some(photo))
    }

    /// Nil: they changed their mind.
    private func take(_ photo: Data??) {
        guard let photo else { return sheet = nil }
        if let photo { sheet = .composer(photo) } else {
            sheet = nil
            trouble = "This phone couldn't read that photo. If it's kept in iCloud, it may need a signal."
        }
    }
}

/// The phone's own camera.
private struct CameraPicker: UIViewControllerRepresentable {
    /// Nil when they changed their mind.
    let took: (UIImage?) -> Void

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let camera = UIImagePickerController()
        camera.sourceType = .camera
        camera.delegate = context.coordinator
        return camera
    }

    func updateUIViewController(_: UIImagePickerController, context: Context) {}
    func makeCoordinator() -> Coordinator { Coordinator(took: took) }

    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let took: (UIImage?) -> Void
        init(took: @escaping (UIImage?) -> Void) { self.took = took }

        func imagePickerController(_: UIImagePickerController, didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            took(info[.originalImage] as? UIImage)
        }

        func imagePickerControllerDidCancel(_: UIImagePickerController) { took(nil) }
    }
}

/// The photo, a question about it, and sending it.
struct ShowMeComposer: View {
    let photo: Data
    var asking: String?
    let send: (String) -> Void
    let cancel: () -> Void
    @State private var words = ""

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let asking {
                        Label { Text("It's asking you: \(asking) If you send this first, that counts as a no.") } icon: {
                            Image(systemName: "questionmark.circle").foregroundStyle(.orange)
                        }
                        .font(.subheadline)
                        .accessibilityIdentifier("askingMeanwhile")
                    }
                    if let image = UIImage(data: photo) {
                        Image(uiImage: image).resizable().scaledToFit().frame(maxWidth: .infinity, maxHeight: 420)
                            .clipShape(RoundedRectangle(cornerRadius: 14)).accessibilityLabel("The photo you're about to send")
                    }
                    TextField("Ask about it, if you like", text: $words, axis: .vertical)
                        .lineLimit(1...4)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 20))
                        .accessibilityIdentifier("aboutPhoto")
                    Text("It goes to the assistant on your Mac, which has Claude look at it. Where it was taken isn't sent with it.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                .padding()
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle("Show a photo")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel", action: cancel) }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Send") { send(words) }.accessibilityIdentifier("sendPhoto")
                }
            }
        }
    }
}
