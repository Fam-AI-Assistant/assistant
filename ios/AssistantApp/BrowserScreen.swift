// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI
import WebKit

/// The browser: where it is, the page, and the ways round it.
struct BrowserScreen: View {
    @ObservedObject var session: BrowserSession
    let assistant: String
    let close: () -> Void

    @State private var words = ""
    @FocusState private var writing: Bool

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                TextField("A site, or words to look for", text: $words)
                    .focused($writing)
                    .keyboardType(.webSearch)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.go)
                    .onSubmit { session.go(typed: words) }
                    .multilineTextAlignment(writing || words.isEmpty ? .leading : .center)
                    .padding(.horizontal, 12)
                    .frame(minHeight: 40)
                    .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
                    .accessibilityLabel("Address")
                    .accessibilityIdentifier("address")
                Button(action: close) { Image(systemName: "xmark").font(.body.weight(.semibold)).frame(width: 44, height: 44).contentShape(Rectangle()) }
                    .accessibilityLabel("Put it away")
                    .accessibilityIdentifier("putAway")
            }
            .padding(.leading)
            .padding(.trailing, 6)
            .padding(.bottom, 4)
            HStack(spacing: 0) {
                button("chevron.left", "Back", session.canGoBack) { session.back() }
                button("chevron.right", "Forward", session.canGoForward) { session.forward() }
                if session.progress == nil { button("arrow.clockwise", "Load it again", !session.blank) { session.reload() } } else { button("xmark.circle", "Stop loading", true) { session.stop() } }
                button("safari", "Open in Safari", !session.blank) { Task { await session.openInSafari() } }
            }
            .frame(maxWidth: ConversationView.widest)
            if session.helping { said("\(assistant) is using this page", "hand.tap").accessibilityIdentifier("helping") }
            if let note = session.note { said(note, "info.circle").accessibilityIdentifier("browserNote") }
            Divider().overlay(alignment: .leading) {
                if let p = session.progress { GeometryReader { r in Rectangle().fill(.tint).frame(width: r.size.width * p, height: 2) } }
            }
            if session.blank {
                Text("Every page is checked by your Mac before it opens. Closing this signs you out of everything in it.")
                    .foregroundStyle(.secondary).multilineTextAlignment(.center).padding().frame(maxWidth: 420, maxHeight: .infinity)
            } else {
                PageView(web: session.web).accessibilityIdentifier("page")
            }
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility2)
        // Only a button closes it, and each one answers the page.
        .alert(session.site, isPresented: Binding(get: { session.question != nil }, set: { _ in }), presenting: session.question) { q in
            if q.isAsked { Button("Cancel", role: .cancel) { session.answer(false) } }
            Button("OK") { session.answer(true) }
        } message: { Text($0.words) }
        .onAppear { if !writing { words = session.site } }
        .onChangeValue(of: session.site) { if !writing { words = $0 } }
        .onChangeValue(of: writing) { if !$0 { words = session.site } }
    }

    private func said(_ words: String, _ picture: String) -> some View {
        Label(words, systemImage: picture).font(.footnote).foregroundStyle(.secondary).padding(.horizontal).padding(.vertical, 6)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func button(_ picture: String, _ name: String, _ on: Bool, _ act: @escaping () -> Void) -> some View {
        Button(action: act) { Image(systemName: picture).frame(maxWidth: .infinity, minHeight: 44).contentShape(Rectangle()) }
            .disabled(!on)
            .accessibilityLabel(name)
    }
}

/// The page itself. It stays the same one when this comes and goes.
private struct PageView: UIViewRepresentable {
    let web: WKWebView

    func makeUIView(context: Context) -> UIView { UIView() }

    func updateUIView(_ room: UIView, context: Context) {
        guard web.superview !== room else { return }
        web.frame = room.bounds
        web.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        room.addSubview(web)
    }
}
