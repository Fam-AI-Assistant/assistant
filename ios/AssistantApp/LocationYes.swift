// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import LocalAuthentication
import SwiftUI

/// Face ID, or the passcode where there's none. It stops a quick tap on a phone
/// left lying open. It doesn't stop somebody who knows the passcode, which is
/// what the reminder is for.
enum Unlocking {
    static func prove(_ why: String) async -> LocationSync.Proof {
        let asks = LAContext()
        var trouble: NSError?
        guard asks.canEvaluatePolicy(.deviceOwnerAuthentication, error: &trouble) else {
            return trouble?.code == LAError.passcodeNotSet.rawValue ? .noPasscode : .no
        }
        return (try? await asks.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: why)) == true ? .yes : .no
    }
}

/// What the cards say, with the real names and numbers in it.
enum SharingWords {
    /// "Sam", "Sam and Alex", "Sam, Alex and Kim"
    static func list(_ names: [String]) -> String {
        guard let last = names.last else { return "Nobody" }
        return names.count == 1 ? last : names.dropLast().joined(separator: ", ") + " and " + last
    }

    static func days(_ n: Int) -> String { n == 1 ? "1 day" : "\(n) days" }

    /// What a yes to this card lets them see.
    static func seen(_ card: SharingNow.Card) -> String {
        card.drives
            ? "They'll see where you are, how fresh that is, your battery, how fast you're going in a car, and each drive: its route, miles, minutes and top speed. "
              + "The phone can't tell whether you're driving or riding along. In a car it uses GPS, so a long drive takes some of its battery."
            : "They'll see where you are, how fresh that is, and your battery."
    }

    /// Where it's kept, and for how long. `mine`: it's their own Mac.
    static func kept(_ card: SharingNow.Card, owner: String, mine: Bool) -> String {
        "It's kept on \(mine ? "your own" : "\(owner)'s") Mac, not by a location company: "
            + (card.drives ? "your latest spot, until the next one, and drives for \(days(card.days))." : "only your latest spot, until the next one.")
    }

    static func whose(_ owner: String, mine: Bool) -> String {
        mine ? "You own that Mac, so you could open its files." : "\(owner) owns that Mac, set up this app, and could open its files."
    }

    /// What a child is told. Nobody asks them for a yes.
    static func child(_ card: SharingNow.Card) -> String {
        "\(list(card.names.map(\.name))) can see where this phone is\(card.drives ? ", how fast it's going, and the drives it was on" : ""), so they can find you. "
            + "Ask them if you wonder about it. If it stops working, they'll be told."
    }

    static func disk(_ locked: Bool?, owner: String, mine: Bool) -> String? {
        switch locked {
        case true?: return nil
        case false?: return "\(mine ? "Your" : "\(owner)'s") Mac's disk isn't locked (FileVault is off), so whoever has that Mac could read what's on it, this too."
        case nil: return "Whether \(mine ? "your" : "\(owner)'s") Mac's disk is locked couldn't be told."
        }
    }

    /// What's in the way of their drives, on this phone.
    static func motion(_ access: ChipAccess) -> String? {
        switch access {
        case .on: return nil
        case .off: return "Motion & Fitness is switched off for this app in iOS's Settings. This phone can't tell when it's in a car without it, so your speed and drives aren't shown."
        case .none: return "This device can't tell when it's in a car, so its speed and drives aren't shown."
        case .notAsked: return "iOS hasn't been asked yet whether this app may know when the phone is in a car. Until then your speed and drives aren't shown."
        }
    }

    /// What's in the way of the dot, on this phone.
    static func access(_ access: LocationAccess, precise: Bool) -> String? {
        switch access {
        case .off: return "Location is switched off for this app in iOS's Settings, so nothing is shown."
        case .notAsked: return "iOS hasn't been asked yet whether this app may know where the phone is."
        case .whileOpen: return "iOS lets this app know where the phone is only while it's open, so that's the only time the dot moves. For the rest, choose Always."
            + (precise ? "" : " Precise Location is off too, so it's a wide circle and never a place's name.")
        case .always: return precise ? nil : "Precise Location is off for this app, so it's a wide circle and never a place's name."
        }
    }
}

extension View {
    /// Nothing of this is in the picture iOS keeps for its app switcher.
    func plainWhenAway() -> some View { modifier(PlainWhenAway()) }
}

private struct PlainWhenAway: ViewModifier {
    @State private var away = false

    func body(content: Content) -> some View {
        content
            .overlay { if away { Rectangle().fill(Color(.systemBackground)).ignoresSafeArea().accessibilityHidden(true) } }
            .onReceive(NotificationCenter.default.publisher(for: UIApplication.didEnterBackgroundNotification)) { _ in away = true }
            .onAppActive { away = !$0 }
    }
}

// MARK: - the card

/// Asks a grown-up whether they'll share, with whom; or tells a child who can
/// see them. Before any question of iOS's.
struct SharingCard: View {
    @ObservedObject var location: LocationSync
    /// They came to change who, and it isn't the first time.
    var changing = false
    /// Somebody they were just asked about, and said to keep.
    var keeping: String?
    let done: () -> Void
    @State private var ticked: Set<String> = []
    @State private var phones: Set<String> = []
    @State private var began = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let how = location.how { how.card.isChilds ? AnyView(childs(how)) : AnyView(theirs(how)) } else {
                    Text("The family map isn't on for this phone just now.")
                    Button("Close", action: done).frame(minHeight: 44)
                }
            }
            .frame(maxWidth: 560, alignment: .leading)
            .frame(maxWidth: .infinity)
            .padding()
        }
        .onAppear {
            guard !began, let how = location.how else { return }
            began = true
            if changing { ticked = Set(how.ticked + [keeping].compactMap { $0 }) }        // the first time, nobody is ticked to start
            phones = Set(how.phones.filter(\.looks).map(\.id))
        }
        .plainWhenAway()
    }

    private func theirs(_ how: SharingNow) -> some View {
        let mine = location.isTheirMac
        return VStack(alignment: .leading, spacing: 18) {
            Text("Share where you are?").font(.title.weight(.semibold)).accessibilityAddTraits(.isHeader)
            if how.card.names.isEmpty {
                Text("Nobody else can be on the map yet. It would show your own dot, to you.")
            } else {
                Text("Tick who you want to share with. You'll see them and they'll see you.")
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(how.card.names) { one in
                        tick(one.name, one.child ? "A child: sees you, and is on the map too" : nil, on: ticked.contains(one.id), "tick-\(one.id)") {
                            if ticked.remove(one.id) == nil { ticked.insert(one.id) }
                        }
                    }
                }
            }
            Text(SharingWords.seen(how.card))
            (Text(SharingWords.kept(how.card, owner: how.owner, mine: mine) + " ") + Text(SharingWords.whose(how.owner, mine: mine)).bold())
            if let disk = SharingWords.disk(how.filevault, owner: how.owner, mine: mine) { Text(disk) }
            Text("You can stop any time, right here in the app, with everyone or with one person. No message goes out, but they'll be able to tell.")
            if !how.phones.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    Text("Your other phones that may show the map too:")
                    ForEach(how.phones) { p in
                        tick(p.name, nil, on: phones.contains(p.id), "phone-\(p.id)") { if phones.remove(p.id) == nil { phones.insert(p.id) } }
                    }
                }
            }
            trouble
            Button { Task { if await location.agree(ticked, phones: phones) { done() } } } label: { Text(yes(how)).frame(maxWidth: .infinity) }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .disabled(location.busy || ticked.isEmpty && !how.card.names.isEmpty)
                .accessibilityIdentifier("shareYes")
            Button {
                if !changing { location.notNow() }
                done()
            } label: { Text(changing ? "Leave it as it is" : "Not now").frame(maxWidth: .infinity) }
                .buttonStyle(.bordered)
                .controlSize(.large)
                .disabled(location.busy)
                .accessibilityIdentifier("shareNotNow")
            if !how.shares {
                VStack(alignment: .leading, spacing: 2) {
                    Button("Only look, and don't share mine") { Task { if await location.agree([], share: false, phones: phones) { done() } } }
                        .multilineTextAlignment(.leading).frame(minHeight: 44).disabled(location.busy).accessibilityIdentifier("onlyLook")
                    Text("You'd see only the children you look after.").font(.footnote).foregroundStyle(.secondary)
                }
            }
            if !changing { Text("\u{201C}Not now\u{201D} is a full answer. You aren't asked again, and it waits in Settings.").font(.footnote).foregroundStyle(.secondary) }
            MadeToDoThis(how: how)
        }
    }

    private func yes(_ how: SharingNow) -> String {
        if how.card.names.isEmpty { return "Yes, show my own dot" }
        return ticked.isEmpty ? "Tick somebody first" : "Yes, share with \(SharingWords.list(how.card.names.filter { ticked.contains($0.id) }.map(\.name)))"
    }

    private func childs(_ how: SharingNow) -> some View {
        VStack(alignment: .leading, spacing: 18) {
            Text("Who can see where you are").font(.title.weight(.semibold)).accessibilityAddTraits(.isHeader)
            Text(SharingWords.child(how.card)).accessibilityIdentifier("childWords")
            trouble
            Button { Task { if await location.shown() { done() } } } label: { Text("OK").frame(maxWidth: .infinity) }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .disabled(location.busy)
                .accessibilityIdentifier("childOK")
            // Their OK couldn't be taken. It's asked again another time, and the rest of the app isn't kept from them.
            if location.note != nil, !location.busy { Button("Close", action: done).frame(minHeight: 44).accessibilityIdentifier("childClose") }
            Grown(location: location, done: done)
            MadeToDoThis(how: how)
        }
    }

    @ViewBuilder
    private var trouble: some View {
        if let note = location.note { Label(note, systemImage: "info.circle").font(.subheadline).accessibilityIdentifier("shareNote") }
    }

    private func tick(_ name: String, _ more: String?, on: Bool, _ id: String, _ press: @escaping () -> Void) -> some View {
        Button(action: press) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Image(systemName: on ? "checkmark.square.fill" : "square").font(.title3).foregroundStyle(on ? Color.accentColor : .secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text(name)
                    if let more { Text(more).font(.footnote).foregroundStyle(.secondary) }
                }
                Spacer(minLength: 0)
            }
            .multilineTextAlignment(.leading)
            .padding(.vertical, 8)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(location.busy)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(on ? [.isButton, .isSelected] : .isButton)
        .accessibilityIdentifier(id)
    }
}

/// On a child's card and page. Somebody could be listed as a child who isn't one.
private struct Grown: View {
    @ObservedObject var location: LocationSync
    let done: () -> Void
    @State private var sure = false

    var body: some View {
        Button("I'm 18 or older") { sure = true }
            .font(.subheadline).frame(minHeight: 44).accessibilityIdentifier("grown")
            .confirmationDialog("Are you 18 or older?", isPresented: $sure, titleVisibility: .visible) {
                Button("Yes, stop it now") {
                    location.grown()
                    done()
                }
            } message: {
                Text("This phone stops showing where it is, right away, and what was kept is deleted. The grown-ups hear only that it stopped. From then on, only a yes of your own can start it.")
            }
    }
}

/// "Is somebody making you do this?", kept in the app. Opening it is told to nobody.
private struct MadeToDoThis: View {
    let how: SharingNow
    @State private var open = false

    var body: some View {
        Button("Is somebody making you do this?") { open = true }
            .font(.footnote).multilineTextAlignment(.leading).frame(minHeight: 44).accessibilityIdentifier("madeTo")
            .sheet(isPresented: $open) { MadeToPage(how: how) { open = false } }
    }
}

struct MadeToPage: View {
    let how: SharingNow
    let close: () -> Void

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    ForEach(MadeToPage.words(how), id: \.self) { Text($0) }
                    if !how.helpline.isEmpty {
                        Text("Somebody to talk to: \(how.helpline)").font(.headline).textSelection(.enabled).accessibilityIdentifier("helpline")
                    }
                }
                .frame(maxWidth: 560, alignment: .leading)
                .frame(maxWidth: .infinity)
                .padding()
            }
            .navigationTitle("It's yours to decide")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Close", action: close) } }
        }
        .plainWhenAway()
    }

    static func words(_ how: SharingNow) -> [String] {
        let child = how.card.isChilds
        return [
            child ? "Nobody should use this to scare you. If somebody does, tell a grown-up you trust, at home, at school or anywhere else."
                : "You can say no. You can also say yes now and stop later, with one tap.",
            child ? "" : "Stopping can be seen: your dot is gone from their map. No message goes out, and the assistant won't say when or why.",
            child ? "" : "If a child on the map is with you, their dot shows where you both are.",
            "This is only this app. Apple's own Safety Check shows who else can see where you are: iOS's Settings, Privacy & Security, Safety Check.",
            "Nobody is told that you opened this page. If you're in danger now, call the emergency number where you are.",
        ].filter { !$0.isEmpty }
    }
}

// MARK: - the page about it

/// Who can see this phone, and stopping. It waits in Settings, and it's where the phone's own reminder leads.
struct SharingPage: View {
    @ObservedObject var location: LocationSync
    @State private var changing: Changing?

    private struct Changing: Identifiable {
        let id = UUID()
        /// Whom they said to keep.
        var keeping: String?
    }

    var body: some View {
        Form {
            if let how = location.how { how.card.isChilds ? AnyView(childs(how)) : AnyView(theirs(how)) } else if location.kept.on { unanswered } else {
                Section {
                    Text(location.kept.owes.contains { ["end", "grown"].contains($0.what) } ? "Stopped on this phone. Your Mac hears of it as soon as it answers."
                         : "The family map isn't on for this phone, or your Mac isn't answering.")
                }
            }
            if let note = location.note { Section { Label(note, systemImage: "info.circle") } }
        }
        .navigationTitle("Where you are")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(item: $changing) { it in SharingCard(location: location, changing: location.how?.shares == true, keeping: it.keeping) { changing = nil } }
        .task {
            location.note = nil
            await location.refresh()
            await location.lookedAtIt()
        }
        .plainWhenAway()
    }

    /// The Mac hasn't said how things stand. Stopping doesn't wait for it.
    @ViewBuilder
    private var unanswered: some View {
        Section { Text("This phone shares where it is. Your Mac isn't answering just now, so who with can't be shown.") }
        standing
        if location.kept.yes?.kind == "child" { Section { Grown(location: location) {} } } else { stops(everybody: true) }
    }

    @ViewBuilder
    private func theirs(_ how: SharingNow) -> some View {
        if how.shares {
            if !how.again.isEmpty { asked(how) }
            Section {
                ForEach(how.ticked, id: \.self) { id in
                    HStack {
                        Text(how.name(id))
                        Spacer()
                        Button("Stop") { location.stop(with: id) }.buttonStyle(.borderless).foregroundStyle(.red)
                            .accessibilityLabel("Stop sharing with \(how.name(id))").accessibilityIdentifier("stop-\(id)")
                    }
                }
                if how.ticked.isEmpty, how.again.isEmpty { Text("Nobody but you") }
                Button("Change who, or your other phones") { changing = Changing() }.accessibilityIdentifier("changeWho")
            } header: { Text("You share where you are with") } footer: {
                Text(SharingWords.seen(how.card) + " " + SharingWords.kept(how.card, owner: how.owner, mine: location.isTheirMac)
                     + (how.more ? " That's what this house shares now. Yours stays at what you agreed to until you say yes to more, under Change." : ""))
            }
            standing
            stops(everybody: true)
        } else if !how.other.isEmpty {
            Section {
                Text("Your sharing is on your other phone, \(how.other).")
                if !how.looks { Text("To see the map here too, open this page on that phone, and tick this one under Change.") }
            }
            stops(everybody: true)
        } else {
            Section {
                Text(how.looks ? "You don't share where you are. You see the children you look after." : "You don't share where you are, and you aren't shown anybody.")
                Button("Share where you are\u{2026}") { changing = Changing() }.accessibilityIdentifier("startSharing")
            }
            if how.looks { stops(everybody: false) }
        }
        if !how.children.isEmpty {
            Section {
                ForEach(how.children) { one in Button("Stop it for \(one.name)", role: .destructive) { location.stopChild(one.id) } }
            } header: { Text("Children you look after") } footer: {
                Text("Their dot goes for everybody, right away. The owner of the Mac can turn it on again, and you'd be told.")
            }
        }
        Section { MadeToDoThis(how: how) }
    }

    /// "Alex has a new phone. Keep sharing with Alex?"
    private func asked(_ how: SharingNow) -> some View {
        Section {
            ForEach(how.again, id: \.self) { id in
                VStack(alignment: .leading, spacing: 8) {
                    Text("\(how.name(id)) has a new phone. Keep sharing with \(how.name(id))?")
                    HStack(spacing: 24) {
                        Button("Keep sharing") {
                            // The house shares more by now than they said yes to: they read that first.
                            if how.more { changing = Changing(keeping: id) } else { Task { await location.agree(Set(how.ticked + [id])) } }
                        }
                        Button("Stop", role: .destructive) { location.stop(with: id); Task { await location.lookedAtIt() } }
                    }
                    .buttonStyle(.borderless)
                    .disabled(location.busy)
                }
            }
        } footer: { Text("Until you say, they don't see you and you don't see them.") }
    }

    @ViewBuilder
    private var standing: some View {
        let words = [SharingWords.access(location.access, precise: location.isPrecise), location.sharesDrives ? SharingWords.motion(location.motion) : nil].compactMap { $0 }
        if !words.isEmpty {
            Section {
                ForEach(words, id: \.self) { Text($0) }
                Link("Open iOS's Settings", destination: URL(string: UIApplication.openSettingsURLString)!)
            } header: { Text("On this phone") }
        }
    }

    private func stops(everybody: Bool) -> some View {
        Section {
            Button(everybody ? "Stop sharing with everyone" : "Stop looking", role: .destructive) { location.stop() }.accessibilityIdentifier("stopAll")
            if everybody { Button("Stop, and let what's kept run out by itself") { location.stop(forget: false) } }
        } footer: {
            Text(everybody ? "The first deletes what's kept. Either way nobody else can see where you are from then on. With no signal, this phone stops at once and tells the Mac as soon as it can; until then they still see the last spot it had. No message goes out, but they'll be able to tell." : "")
        }
    }

    @ViewBuilder
    private func childs(_ how: SharingNow) -> some View {
        Section {
            Text(how.shares ? SharingWords.child(how.card) : "Nobody can see where this phone is.")
            if !how.other.isEmpty { Text("It's your other phone, \(how.other), that shows where you are.") } else if !how.shares || how.ask {
                Button("See who could") { changing = Changing() }
            }
        }
        if how.shares {
            standing
            Section { ToldAboutThem(location: location) } header: { Text("Who's told when you get somewhere") }
        }
        Section {
            Grown(location: location) {}
            MadeToDoThis(how: how)
        }
    }
}

extension LocationSync {
    /// Whether the Mac it's kept on is this person's own.
    var isTheirMac: Bool { how.map { !$0.owner.isEmpty && $0.owner == settings.me?.person } ?? false }
}
