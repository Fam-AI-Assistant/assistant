// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import SwiftUI
import UIKit

// Adding this phone. The Mac shows a square code (setup's phone step), and this
// scans it. The code holds the Mac's name, a port and a one-time code, never a
// key. This phone then makes its own key, sends the public half, and asks until
// the owner has said yes or no at the Mac. Both screens show the same four
// digits meanwhile. The Mac's side is assistant/phone_pair.py.

/// What the square code says.
struct SetupCode: Equatable {
    let host: String
    let port: Int
    let code: String

    enum Read: Equatable {
        case code(SetupCode)
        /// One of ours, from an assistant this app is too old for.
        case newer
        case notOurs
    }

    static func read(_ text: String) -> Read {
        struct Kind: Decodable { let assistant: Int }
        struct Said: Decodable { let host: String, port: Int, code: String }
        let data = Data(text.utf8)
        guard data.count <= 1000, let kind = try? JSONDecoder().decode(Kind.self, from: data), kind.assistant > 0 else {
            return .notOurs
        }
        guard kind.assistant == 1 else { return .newer }
        guard let said = try? JSONDecoder().decode(Said.self, from: data),
              isTailscale(said.host), (1...65535).contains(said.port),
              said.code.range(of: "^[A-Za-z0-9_-]{10,100}$", options: .regularExpression) != nil else { return .notOurs }
        return .code(SetupCode(host: said.host, port: said.port, code: said.code))
    }

    /// A Mac's name on somebody's own Tailscale network, and nothing else: no
    /// other address is ever asked.
    static func isTailscale(_ host: String) -> Bool {
        host.count <= 253 && host.range(of: "^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.){2,}ts\\.net$", options: .regularExpression) != nil
    }
}

/// The scan, the asking and what came of it. The camera, the network and what's
/// kept are handed in, so the order can be tested.
@MainActor
final class SetupPairing: ObservableObject {
    enum Step: Equatable {
        case scanning
        /// Is this your Mac? Anybody can make a square code, and a stranger's
        /// machine can have a Tailscale name too, so nothing is sent before the yes.
        case check(mac: String)
        /// Asking the Mac. `digits` once it has heard, and what's in the way, if anything is.
        case asking(digits: String?, note: String?)
        case problem(String)
        case done
    }

    /// The code is good for ten minutes at the Mac.
    static let most: TimeInterval = 600

    @Published private(set) var step: Step = .scanning
    /// The asking, while it goes on.
    private(set) var asking: Task<Void, Never>?
    private var checked: (code: SetupCode, name: String)?
    /// Goes up with each try, so one that was given up can't change the next.
    private var tries = 0
    private let settings: SettingsStore
    private let make: () throws -> PhoneKey
    private let open: (Data) throws -> PhoneKey
    private let client: (SetupCode, PhoneKey) -> BridgeClient
    private let sleep: () async throws -> Void
    private let now: () -> Date

    init(settings: SettingsStore,
         make: @escaping () throws -> PhoneKey = PhoneKey.make,
         open: @escaping (Data) throws -> PhoneKey = { try PhoneKey(saved: $0) },
         client: @escaping (SetupCode, PhoneKey) -> BridgeClient = { BridgeClient(host: $0.host, port: $0.port, key: $1) },
         sleep: @escaping () async throws -> Void = { try await Task.sleep(nanoseconds: 1_500_000_000) },
         now: @escaping () -> Date = { Date() }) {
        self.settings = settings
        self.make = make
        self.open = open
        self.client = client
        self.sleep = sleep
        self.now = now
    }

    /// A code was read. `name` is what the owner calls this phone.
    func scanned(_ text: String, name: String) {
        guard step == .scanning else { return }
        let code: SetupCode
        switch SetupCode.read(text) {
        case .notOurs: return problem("That isn't the code from setup. It's the square one your Mac shows under Phone.")
        case .newer: return problem("That code is from a newer version than this app. Put the newest app on this phone first.")
        case .code(let c): code = c
        }
        if let there = settings.pairing, there.host != code.host {
            return problem("This phone is already paired with another Mac. Take it off first, in Settings here, then scan this again.")
        }
        guard !settings.waiting else { return problem("This phone can't open its Keychain yet. Lock it, unlock it and try again.") }
        if settings.pairing != nil || settings.held.asked?.host == code.host { return begin(code, name) }      // it's been asked
        checked = (code, name)
        step = .check(mac: code.host)
    }

    /// It's their Mac.
    func yes() {
        guard case .check = step, let (code, name) = checked else { return }
        begin(code, name)
    }

    /// Goes on with one the Mac had heard, after the app or this screen was closed.
    func resume() {
        guard step == .scanning, let was = settings.held.asked, was.heard else { return }
        begin(SetupCode(host: was.host, port: was.port, code: was.code), was.name)
    }

    /// The screen has gone. What's kept stays, for resume().
    func close() { asking?.cancel() }

    /// Back to the camera, for another code.
    func startOver() {
        tries += 1
        asking?.cancel()
        heard(false)
        step = .scanning
    }

    func again() { step = .scanning }

    private func begin(_ code: SetupCode, _ name: String) {
        // The same Mac gets the same key, in this try or another: it ties a code to
        // the first key it hears, and its list has this phone once.
        let was = settings.held.asked.flatMap { $0.host == code.host ? $0 : nil }
        let key: PhoneKey
        do {
            key = try (was?.key ?? settings.pairing?.key).flatMap { try? open($0) } ?? make()
        } catch {
            return problem("This phone couldn't make its key. It needs a passcode, and the security chip every iPhone since 2013 has.")
        }
        let heard = was?.heard == true && was?.code == code.code && was?.key == key.saved
        guard settings.note(Asked(host: code.host, port: code.port, code: code.code, key: key.saved, name: name, heard: heard)) else {
            return problem("This phone couldn't save its key, so nothing was sent. Lock it, unlock it and try again.")
        }
        tries += 1
        step = .asking(digits: nil, note: nil)
        asking = Task { [tries] in await ask(client(code, key), code, name, heard: heard, mine: tries) }
    }

    private func ask(_ mac: BridgeClient, _ code: SetupCode, _ name: String, heard: Bool, mine: Int) async {
        let digits = mac.key.digits(code: code.code), end = now().addingTimeInterval(SetupPairing.most)
        var heard = heard, turnedAway = 0
        while !Task.isCancelled {
            do {
                let got = try await mac.pair(code: code.code, name: name)
                guard mine == tries else { return }
                turnedAway = 0
                switch got.state {
                case .waiting:
                    heard = true
                    self.heard(true)
                    step = .asking(digits: digits, note: nil)
                case .inside: return keep(mac, code, got.assistant)
                case .no: return await finish(mac, code, heard, mine, "The Mac said no, so this phone wasn't added.")
                case .closed: return await finish(mac, code, heard, mine, SetupPairing.ended)
                case .another: return over("Another phone has used that code already. Start again at the Mac for a new one.")
                }
            } catch let e as DoorError {
                guard mine == tries else { return }
                switch e {
                case .notPaired, .notHere:
                    // The Mac has stopped adding, or iOS sent that twice. Asked once
                    // more, signed afresh. No more than that: these count at the door.
                    turnedAway += 1
                    if turnedAway > 1 { return over(SetupPairing.ended) }
                    if heard {                // it may have said yes, and the answer was lost on the way
                        do {
                            let me = try await mac.me(again: false)
                            guard mine == tries else { return }
                            return keep(mac, code, me.assistant)
                        } catch DoorError.notPaired {
                        } catch {
                            turnedAway = 0    // it didn't say
                        }
                        guard mine == tries else { return }
                    }
                case .noAnswer, .went:        // it may be back in a moment
                    step = .asking(digits: heard ? digits : nil, note: e.words)
                case .anotherLogin, .clock, .trouble: return problem(e.words)
                }
            } catch { break }                 // the screen was closed
            if now() > end { return await finish(mac, code, heard, mine, SetupPairing.ended) }
            do { try await sleep() } catch { break }
            guard mine == tries else { return }
        }
        if mine == tries { step = .scanning }
    }

    static let ended = "That code isn't good any more. Start again at the Mac for a new one."

    private func keep(_ mac: BridgeClient, _ code: SetupCode, _ assistant: String?) {
        let name = assistant.flatMap { $0.isEmpty ? nil : $0 } ?? AppVersion.name
        guard settings.save(Pairing(host: code.host, port: code.port, key: mac.key.saved, assistant: name)) else {
            return problem("The Mac added this phone, but the phone couldn't save that. Lock it, unlock it, then open this again.")
        }
        step = .done
    }

    /// It ended without a yes this phone heard. It may be in all the same: the
    /// answer got lost, or this went on after the app was closed and the Mac has
    /// a new code up by now. So one the Mac had heard asks before it says so.
    private func finish(_ mac: BridgeClient, _ code: SetupCode, _ heard: Bool, _ mine: Int, _ why: String) async {
        guard heard else { return over(why) }
        do {
            let me = try await mac.me(again: false)
            if mine == tries { keep(mac, code, me.assistant) }
        } catch DoorError.notPaired {
            if mine == tries { over(why) }
        } catch {                             // nobody knows: resume() asks again next time
            if mine == tries { problem((error as? DoorError ?? .noAnswer).words) }
        }
    }

    private func over(_ why: String) {
        heard(false)
        problem(why)
    }

    private func heard(_ yes: Bool) {
        guard var asked = settings.held.asked, asked.heard != yes else { return }
        asked.heard = yes
        settings.note(asked)
    }

    private func problem(_ why: String) { step = .problem(why) }
}

/// The sheet: scan, wait for the yes, done.
struct SetupScanSheet: View {
    @ObservedObject var settings: SettingsStore
    @StateObject private var pairing: SetupPairing
    @State private var name = UIDevice.current.name
    @State private var camera: Camera = .asking
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL

    enum Camera { case asking, ready, refused, none }

    init(settings: SettingsStore, pairing: SetupPairing? = nil) {
        self.settings = settings
        _pairing = StateObject(wrappedValue: pairing ?? SetupPairing(settings: settings))
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 20) { content }
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 480)
                    .frame(maxWidth: .infinity)
                    .padding()
            }
            .navigationTitle("Add this phone")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    if pairing.step != .done { Button("Close") { dismiss() } }
                }
            }
        }
        .interactiveDismissDisabled(isAsking)
        .task { await askForCamera() }
        .onAppear { pairing.resume() }
        .onDisappear { pairing.close() }
        .onChangeValue(of: pairing.step) { step in
            if step == .done { Task { await settings.look() } }
        }
    }

    private var isAsking: Bool {
        if case .asking = pairing.step { return true }
        return false
    }

    @ViewBuilder private var content: some View {
        switch pairing.step {
        case .scanning: scanning
        case .check(let mac):
            Text("This code is for the Mac called").foregroundStyle(.secondary)
            Text(mac).font(.headline).accessibilityIdentifier("pairMac")
            Text("Your own Mac shows its name in setup, under Phone. Is it this one?")
            Button { pairing.yes() } label: { Text("Yes, that's my Mac").frame(maxWidth: .infinity) }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
            Button("No") { pairing.again() }
        case .asking(let digits, let note):
            if let digits {
                Text("Your Mac should show the same four digits.").font(.headline)
                Text(digits)
                    .font(.system(size: 64, weight: .semibold, design: .rounded).monospacedDigit())
                    .accessibilityLabel(digits.map(String.init).joined(separator: " "))
                    .accessibilityIdentifier("pairDigits")
                Text("If they match, say yes at the Mac. If they don't, say no.").foregroundStyle(.secondary)
            } else {
                Text("Asking your Mac").font(.headline)
            }
            ProgressView()
            if let note { Text(note).font(.footnote) }
            Button("Scan another code") { pairing.startOver() }.font(.footnote)
        case .problem(let why):
            Text(why).accessibilityIdentifier("pairProblem")
            Button("Scan again") { pairing.again() }.buttonStyle(.borderedProminent)
        case .done:
            Image(systemName: "checkmark.circle.fill").font(.system(size: 56)).foregroundStyle(.green).accessibilityHidden(true)
            Text("This phone is in. \(settings.assistant) can hear from it now.").font(.headline)
            Button("Done") { dismiss() }.buttonStyle(.borderedProminent)
        }
    }

    @ViewBuilder private var scanning: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("What the Mac should call this phone").font(.footnote).foregroundStyle(.secondary)
            TextField("iPhone", text: $name)
                .textFieldStyle(.roundedBorder)
                .submitLabel(.done)
                .accessibilityIdentifier("pairName")
        }
        .multilineTextAlignment(.leading)
        switch camera {
        case .asking: ProgressView()
        case .ready:
            Text("Point the camera at the square code on your Mac.")
            QRScannerView { text in
                pairing.scanned(text, name: name)
            }
            .aspectRatio(1, contentMode: .fit)
            .clipShape(RoundedRectangle(cornerRadius: 16))
            .accessibilityLabel("The camera, looking for the code")
        case .refused:
            Text("The camera is off for this app, and the code has to be scanned.")
            Button("Open Settings") {
                if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
            }
        case .none: Text("There's no camera here that can scan the code.")
        }
    }

    private func askForCamera() async {
        guard AVCaptureDevice.default(for: .video) != nil else { return camera = .none }
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized: camera = .ready
        case .notDetermined: camera = await AVCaptureDevice.requestAccess(for: .video) ? .ready : .refused
        default: camera = .refused
        }
    }
}

/// The camera, looking for square codes only. Each new one's words go up once.
struct QRScannerView: UIViewControllerRepresentable {
    let onCode: (String) -> Void

    func makeUIViewController(context: Context) -> Controller {
        let c = Controller()
        c.onCode = onCode
        return c
    }

    func updateUIViewController(_ c: Controller, context: Context) { c.onCode = onCode }

    final class Controller: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
        var onCode: ((String) -> Void)?
        private let session = AVCaptureSession()
        private let queue = DispatchQueue(label: "scanner")       // starting the camera can take a while
        private var preview: AVCaptureVideoPreviewLayer?
        private var last: String?

        override func viewDidLoad() {
            super.viewDidLoad()
            view.backgroundColor = .black
            let output = AVCaptureMetadataOutput()
            guard let device = AVCaptureDevice.default(for: .video), let input = try? AVCaptureDeviceInput(device: device),
                  session.canAddInput(input), session.canAddOutput(output) else { return }
            session.addInput(input)
            session.addOutput(output)
            output.setMetadataObjectsDelegate(self, queue: .main)
            guard output.availableMetadataObjectTypes.contains(.qr) else { return }
            output.metadataObjectTypes = [.qr]
            let layer = AVCaptureVideoPreviewLayer(session: session)
            layer.videoGravity = .resizeAspectFill
            view.layer.addSublayer(layer)
            preview = layer
        }

        override func viewDidLayoutSubviews() {
            super.viewDidLayoutSubviews()
            preview?.frame = view.bounds
        }

        override func viewWillAppear(_ animated: Bool) {
            super.viewWillAppear(animated)
            queue.async { [session] in if !session.isRunning { session.startRunning() } }
        }

        override func viewWillDisappear(_ animated: Bool) {
            super.viewWillDisappear(animated)
            queue.async { [session] in if session.isRunning { session.stopRunning() } }
        }

        func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject],
                            from connection: AVCaptureConnection) {
            guard let text = objects.lazy.compactMap({ ($0 as? AVMetadataMachineReadableCodeObject)?.stringValue }).first,
                  text != last else { return }
            last = text
            onCode?(text)
        }
    }
}
