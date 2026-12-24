// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import MapKit
import SwiftUI

/// Everybody's dot, as this phone's person may see it, and the saved places
/// (assistant/location.py). In memory only, and gone from it when the app is left.
struct MapPage: Decodable, Equatable {
    struct Dot: Decodable, Equatable {
        let lat, lon: Double
        /// How far off it may be, in meters.
        let acc: Double
        let precise: Bool
        /// When that spot was measured, since when they've been there, and when the phone last said anything at all.
        let at, since, heard: Double
        var battery: Int?, charging: Bool?, low: Bool?
        /// The saved place it's at, by name. Empty: none.
        let place: String
        /// Too long ago to go by.
        let old: Bool
        /// On a drive that's shared: in meters a second, whether it's in a car, and where the drive went so far.
        var speed: Double?, car: Bool?, line: [[Double]]?

        var isDriving: Bool { car == true && !old }
    }
    struct Person: Decodable, Equatable, Identifiable {
        let id, name: String
        let me: Bool
        /// Nil alike for somebody who isn't sharing, not with them, or whose phone has said nothing in days.
        let dot: Dot?
    }
    struct Place: Decodable, Equatable, Identifiable {
        let id, name: String
        let lat, lon, radius: Double
        /// Theirs to take off.
        let mine: Bool
    }

    let people: [Person]
    let places: [Place]
    let news: Int

    /// In place of the last one, until the Mac has been asked again.
    static let blank = MapPage(people: [], places: [], news: 0)
}

/// Who's told what, and what they were told (location_alerts.listing, there).
struct MapAlerts: Decodable, Equatable {
    struct Row: Decodable, Equatable, Identifiable {
        /// Who it's about, in their own list. Who's told, in the other.
        let id, name: String
        let place, when, state: String
        /// What a yes to it signs. Only on one about them, and never a child's.
        var mark: String?

        var on: Bool { state == "on" }
        var waits: Bool { state == "waiting" }
        /// "gets to School", "leaves School"
        var does: String { "\(when == "left" ? "leaves" : "gets to") \(place)" }
        var do_: String { "\(when == "left" ? "leave" : "get to") \(place)" }
    }
    struct Can: Decodable, Equatable, Identifiable {
        let id, name: String
        let child: Bool
    }
    struct News: Decodable, Equatable, Identifiable {
        let id: String
        let at: Double
        let text: String
        let new: Bool
    }

    let mine, of_me: [Row]
    let can: [Can]
    let me: String
    let news: [News]
}

/// What a yes to an alert signs, letter for letter (assistant/location_alerts.py).
struct AlertYes: Codable, Equatable {
    static let signs = "assistant-map-alert-1\n"

    let alert, me: String
    let at: Int
}

extension BridgeClient {
    /// The map, now. Only asked with the app open in somebody's hand.
    func familyMap() async throws -> MapPage {
        let said: MapSaid<MapPage> = try await map(MapAsk(what: "look", open: true))
        switch said {
        case .go(let page): return page
        case .stop, .no: throw DoorError.notHere
        case .notNow: throw DoorError.went(wrong: 503)
        }
    }
}

/// What's said of a dot. How fresh it is always comes with it.
enum DotWords {
    static func time(_ at: Double, now: Date = Date()) -> String {
        let then = Date(timeIntervalSince1970: at), hour = then.formatted(date: .omitted, time: .shortened)
        return Calendar.current.isDate(then, inSameDayAs: now) ? hour : "\(then.formatted(.dateTime.weekday(.wide))) \(hour)"
    }

    static func line(_ dot: MapPage.Dot?, me: Bool, now: Date = Date()) -> String {
        guard let dot else { return me ? "Your own dot isn't on the map" : "Not on your map" }
        let spot: String
        if dot.isDriving { spot = "In a car" + (dot.speed.map { ", going \(DriveWords.speed($0))" } ?? "") } else if !dot.place.isEmpty { spot = "At \(dot.place) since \(time(dot.since, now: now))" } else if dot.heard - dot.since >= 600 {
            spot = "In one spot since \(time(dot.since, now: now))"
        } else { spot = "Not at a saved place" }
        return "\(spot). \(fresh(dot, now: now))"
    }

    static func fresh(_ dot: MapPage.Dot, now: Date = Date()) -> String {
        let old = now.timeIntervalSince1970 - dot.heard
        if dot.old { return "Last heard from \(old < 7200 ? "\(Int(old / 60)) minutes ago" : time(dot.heard, now: now)), so this may be out of date." }
        if old < 90 { return "Heard from just now." }
        return old < 7200 ? "Heard from \(max(2, Int(old / 60))) minutes ago." : "Last heard from \(time(dot.heard, now: now))."
    }

    static func battery(_ dot: MapPage.Dot) -> String? {
        guard let left = dot.battery else { return nil }
        return "Battery \(left)%" + (dot.charging == true ? ", charging" : "") + (dot.low == true ? ", Low Power Mode" : "")
    }

    static func initials(_ name: String) -> String {
        name.split(separator: " ").prefix(2).compactMap(\.first).map(String.init).joined().uppercased()
    }
}

// MARK: - the map

/// The map, and under it everybody by name, so nothing on it is only a color or a spot.
struct FamilyMapView: View {
    @ObservedObject var location: LocationSync
    let page: MapPage
    /// Asks the Mac for it again.
    let again: () -> Void
    /// Why there's nothing to show yet, when that's known.
    var trouble: String?
    @State private var goes: DotsOnMap.Goes?
    @State private var center = MapCenter()
    @ScaledMetric(relativeTo: .caption) private var badge: CGFloat = 30

    var body: some View {
        // The map is asked for afresh whenever the app is back. What they were writing over it stays.
        Group { if page == .blank { empty } else { filled } }
            .sheet(item: $location.mapSheet, onDismiss: again) { which in
                Group {
                    switch which {
                    case .alerts: AlertsPage(location: location, places: page.places)
                    case .places: PlacesPage(location: location, places: page.places)
                    case .drives: DrivesPage(location: location, people: page.people)
                    case .add: AddPlace(location: location, start: center.at ?? page.people.first { $0.me }?.dot.map { .init(latitude: $0.lat, longitude: $0.lon) })
                    }
                }
                .plainWhenAway()
            }
            .onDisappear { location.mapSheet = nil }
    }

    private var filled: some View {
        GeometryReader { room in
            VStack(spacing: 0) {
                DotsOnMap(page: page, goes: goes, center: center)
                    .frame(height: max(160, room.size.height * 0.5))
                    .accessibilityHidden(true)              // the list says all of it
                Divider()
                list
            }
        }
    }

    private var empty: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if let trouble {
                    Text(trouble).accessibilityIdentifier("mapTrouble")
                    Button("Try again", action: again).frame(minHeight: 44)
                } else { ProgressView("Asking your Mac").frame(maxWidth: .infinity) }
                sharing
            }
            .frame(maxWidth: ConversationView.widest, alignment: .leading)
            .frame(maxWidth: .infinity)
            .padding()
        }
    }

    private var sharing: some View { action("Who can see you, and stopping", "person.2", "mapSharing") { location.sheet = .sharing } }

    private var isChild: Bool { location.how?.card.isChilds == true }

    private var list: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if location.remindIsDue {
                    Button { location.sheet = .sharing } label: {
                        Label("Check your sharing settings", systemImage: "person.2.badge.gearshape").frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    }
                    Text("Sharing stops by itself if you don't look at them within two weeks.").font(.footnote).foregroundStyle(.secondary).padding(.bottom, 8)
                }
                ForEach(page.people) { one in person(one) }
                actions.padding(.top, 12)
                Text("A dot can be late or wrong, and a phone can be off or left behind. This isn't a safety service: in an emergency, call for help.")
                    .font(.footnote).foregroundStyle(.secondary).padding(.top, 12)
            }
            .frame(maxWidth: ConversationView.widest, alignment: .leading)
            .frame(maxWidth: .infinity)
            .padding()
        }
        .accessibilityIdentifier("mapList")
    }

    private func person(_ one: MapPage.Person) -> some View {
        Button {
            if let dot = one.dot { goes = .init(lat: dot.lat, lon: dot.lon, n: (goes?.n ?? 0) + 1) }
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Group { if one.dot?.isDriving == true { Image(systemName: "car.fill") } else { Text(DotWords.initials(one.name)) } }.font(.caption.weight(.bold)).foregroundStyle(.white).lineLimit(1).frame(width: badge, height: badge)
                    .background(one.dot.map { !$0.old } == true ? Color.accentColor : Color.gray, in: Circle()).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(one.me ? "\(one.name) (you)" : one.name).font(.headline)
                    Text(DotWords.line(one.dot, me: one.me)).font(.subheadline).foregroundStyle(.secondary)
                    if let dot = one.dot {
                        if !dot.precise { Text("Only roughly: Precise Location is off on that phone.").font(.footnote).foregroundStyle(.secondary) }
                        if let battery = DotWords.battery(dot) { Text(battery).font(.footnote).foregroundStyle(.secondary) }
                    }
                }
                Spacer(minLength: 0)
            }
            .multilineTextAlignment(.leading)
            .padding(.vertical, 8)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("person-\(one.id)")
    }

    private var actions: some View {
        VStack(alignment: .leading, spacing: 0) {
            action(page.news > 0 ? "Alerts (\(page.news) new)" : "Alerts", "bell", "mapAlerts") { location.mapSheet = .alerts }
            if location.how?.card.drives == true { action("Drives", "car", "mapDrives") { location.mapSheet = .drives } }
            if !page.places.isEmpty { action("Places", "mappin.and.ellipse", "mapPlaces") { location.mapSheet = .places } }
            if !isChild { action("Add a place", "plus.circle", "mapAdd") { location.mapSheet = .add } }
            sharing
        }
    }

    private func action(_ name: String, _ picture: String, _ id: String, _ press: @escaping () -> Void) -> some View {
        Button(action: press) { Label(name, systemImage: picture).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle()) }
            .accessibilityIdentifier(id)
    }
}

/// Where the map was last moved to.
final class MapCenter {
    var at: CLLocationCoordinate2D?
}

/// Apple's map, with the dots on it. It never shows this phone's own blue dot: what's here is what the others see.
struct DotsOnMap: UIViewRepresentable {
    struct Goes: Equatable { let lat, lon: Double, n: Int }

    let page: MapPage
    let goes: Goes?
    let center: MapCenter

    final class Spot: MKPointAnnotation {
        let letters: String
        let old, driving: Bool

        init(_ one: MapPage.Person, _ dot: MapPage.Dot) {
            (letters, old, driving) = (DotWords.initials(one.name), dot.old, dot.isDriving)
            super.init()
            (coordinate, title) = (.init(latitude: dot.lat, longitude: dot.lon), one.name)
        }
    }
    final class Around: MKCircle { var isPlace = false }

    @MainActor
    final class Hand: NSObject, MKMapViewDelegate {
        var shown: MapPage?
        var went: Goes?
        let center: MapCenter

        init(_ center: MapCenter) { self.center = center }

        func mapView(_ map: MKMapView, viewFor it: MKAnnotation) -> MKAnnotationView? {
            guard let spot = it as? Spot else { return nil }
            let v = map.dequeueReusableAnnotationView(withIdentifier: "dot") as? MKMarkerAnnotationView ?? MKMarkerAnnotationView(annotation: it, reuseIdentifier: "dot")
            v.glyphImage = spot.driving ? UIImage(systemName: "car.fill") : nil
            (v.annotation, v.glyphText, v.markerTintColor, v.displayPriority, v.titleVisibility) = (it, spot.driving ? nil : spot.letters, spot.old ? .systemGray : .tintColor, .required, .visible)
            return v
        }

        func mapView(_ map: MKMapView, rendererFor it: MKOverlay) -> MKOverlayRenderer {
            if let line = it as? MKPolyline { return LineOnMap.drawn(line) }
            guard let around = it as? Around else { return MKOverlayRenderer(overlay: it) }
            let r = MKCircleRenderer(circle: around), color = around.isPlace ? UIColor.systemOrange : UIColor.systemBlue
            (r.fillColor, r.strokeColor, r.lineWidth) = (color.withAlphaComponent(0.12), color.withAlphaComponent(0.6), 1)
            return r
        }

        func mapView(_ map: MKMapView, regionDidChangeAnimated _: Bool) { center.at = map.centerCoordinate }
    }

    func makeCoordinator() -> Hand { Hand(center) }

    func makeUIView(context: Context) -> MKMapView {
        let map = MKMapView()
        (map.delegate, map.showsUserLocation, map.isPitchEnabled) = (context.coordinator, false, false)
        return map
    }

    func updateUIView(_ map: MKMapView, context: Context) {
        let hand = context.coordinator
        if hand.shown != page {
            let first = hand.shown == nil
            hand.shown = page
            map.removeAnnotations(map.annotations)
            map.removeOverlays(map.overlays)
            for one in page.people {
                guard let dot = one.dot else { continue }
                map.addAnnotation(Spot(one, dot))
                let line = LineOnMap.spots(dot.line ?? [])
                if line.count > 1 { map.addOverlay(MKPolyline(coordinates: line, count: line.count)) }
                if !dot.precise || dot.acc > 100 { map.addOverlay(Around(center: .init(latitude: dot.lat, longitude: dot.lon), radius: dot.acc)) }
            }
            for p in page.places {
                let edge = Around(center: .init(latitude: p.lat, longitude: p.lon), radius: p.radius)
                edge.isPlace = true
                map.addOverlay(edge)
            }
            if first { map.setVisibleMapRect(DotsOnMap.all(page), edgePadding: .init(top: 50, left: 40, bottom: 30, right: 40), animated: false) }
        }
        if let goes, goes != hand.went {
            hand.went = goes
            map.setRegion(.init(center: .init(latitude: goes.lat, longitude: goes.lon), latitudinalMeters: 1500, longitudinalMeters: 1500), animated: !UIAccessibility.isReduceMotionEnabled)
        }
    }

    /// Everybody in one view, and never closer than about a kilometer. With no dots, the places; with none of those, the world.
    static func all(_ page: MapPage) -> MKMapRect {
        var spots = page.people.compactMap(\.dot).map { CLLocationCoordinate2D(latitude: $0.lat, longitude: $0.lon) }
        if spots.isEmpty { spots = page.places.map { .init(latitude: $0.lat, longitude: $0.lon) } }
        guard let first = spots.first else { return .world }
        let near = 1000 * MKMapPointsPerMeterAtLatitude(first.latitude)
        return spots.map { c in
            let p = MKMapPoint(c)
            return MKMapRect(x: p.x - near / 2, y: p.y - near / 2, width: near, height: near)
        }.reduce(MKMapRect.null) { $0.union($1) }
    }
}

// MARK: - places

/// A new one: the map is moved until its middle is right.
struct AddPlace: View {
    @ObservedObject var location: LocationSync
    let start: CLLocationCoordinate2D?
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var radius = 150
    @State private var center = MapCenter()

    static let radii = [100, 150, 300, 600]

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                PickSpot(start: start, radius: Double(radius), center: center).accessibilityLabel("Move the map until the place is in the middle")
                Form {
                    Section {
                        TextField("What it's called", text: $name).accessibilityIdentifier("placeName")
                        Picker("How big", selection: $radius) { ForEach(AddPlace.radii, id: \.self) { Text(AddPlace.size($0)).tag($0) } }
                    } footer: { Text("Move the map until the place is in the middle. Everybody on the family map sees it, and its name.") }
                    if let note = location.note { Section { Label(note, systemImage: "info.circle") } }
                }
                .frame(maxHeight: 300)
            }
            .navigationTitle("Add a place")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save", action: save).disabled(name.trimmingCharacters(in: .whitespaces).isEmpty || location.busy).accessibilityIdentifier("placeSave")
                }
            }
            .onAppear { location.note = nil }
        }
    }

    static func size(_ meters: Int) -> String {
        Measurement(value: Double(meters), unit: UnitLength.meters).formatted(.measurement(width: .wide, usage: .road)) + " around"
    }

    private func save() {
        guard let at = center.at else { return }
        Task {
            let took: MapNothing? = await location.change(MapAsk(what: "add_place", name: name, lat: at.latitude, lon: at.longitude, radius: radius))
            if took != nil { dismiss() }
        }
    }
}

/// A map with a ring that stays in its middle.
private struct PickSpot: UIViewRepresentable {
    let start: CLLocationCoordinate2D?
    let radius: Double
    let center: MapCenter

    final class Hand: NSObject, MKMapViewDelegate {
        let center: MapCenter
        var radius = 0.0
        private var ring: MKCircle?

        init(_ center: MapCenter) { self.center = center }

        func draw(_ map: MKMapView) {
            center.at = map.centerCoordinate
            ring.map(map.removeOverlay)
            let new = MKCircle(center: map.centerCoordinate, radius: radius)
            map.addOverlay(new)
            ring = new
        }

        func mapViewDidChangeVisibleRegion(_ map: MKMapView) { draw(map) }

        func mapView(_ map: MKMapView, rendererFor it: MKOverlay) -> MKOverlayRenderer {
            let r = MKCircleRenderer(overlay: it)
            (r.fillColor, r.strokeColor, r.lineWidth) = (UIColor.systemOrange.withAlphaComponent(0.2), .systemOrange, 2)
            return r
        }
    }

    func makeCoordinator() -> Hand { Hand(center) }

    func makeUIView(context: Context) -> MKMapView {
        let map = MKMapView()
        (map.delegate, map.isPitchEnabled, map.isRotateEnabled) = (context.coordinator, false, false)
        if let start { map.setRegion(.init(center: start, latitudinalMeters: 1500, longitudinalMeters: 1500), animated: false) }
        return map
    }

    func updateUIView(_ map: MKMapView, context: Context) {
        guard context.coordinator.radius != radius else { return }
        context.coordinator.radius = radius
        context.coordinator.draw(map)
    }
}

struct PlacesPage: View {
    @ObservedObject var location: LocationSync
    @State var places: [MapPage.Place]
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    ForEach(places) { p in
                        HStack {
                            Text(p.name)
                            Spacer()
                            if p.mine {
                                Button("Take off", role: .destructive) { drop(p) }.buttonStyle(.borderless).disabled(location.busy)
                                    .accessibilityLabel("Take off \(p.name)").accessibilityIdentifier("drop-\(p.id)")
                            }
                        }
                    }
                } footer: { Text("Alerts about a place go when it does. The owner of the Mac can take off any of them, and everybody else their own.") }
                if let note = location.note { Section { Label(note, systemImage: "info.circle") } }
            }
            .navigationTitle("Places")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
            .onAppear { location.note = nil }
        }
    }

    private func drop(_ p: MapPage.Place) {
        Task {
            let took: MapNothing? = await location.change(MapAsk(what: "drop_place", place: p.id))
            if took != nil { places.removeAll { $0.id == p.id } }
        }
    }
}

// MARK: - alerts

/// What they were told, who they're told about, and who's told about them.
struct AlertsPage: View {
    @ObservedObject var location: LocationSync
    let places: [MapPage.Place]
    @Environment(\.dismiss) private var dismiss
    @State private var all: MapAlerts?
    @State private var about = ""
    @State private var place = ""
    @State private var when = "came"

    var body: some View {
        NavigationStack {
            Form {
                if let all {
                    if !all.news.isEmpty {
                        Section {
                            ForEach(all.news) { one in
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(one.text).fontWeight(one.new ? .semibold : .regular)
                                    Text(DotWords.time(one.at)).font(.footnote).foregroundStyle(.secondary)
                                }
                            }
                        } header: { Text("What you were told") }
                    }
                    if !all.of_me.isEmpty {
                        Section { AboutMe(location: location, all: all) { self.all = $0 } } header: { Text("Told about you") } footer: {
                            Text("One that's asked about you is off until you say yes, and you can stop it any time.")
                        }
                    }
                    if !all.mine.isEmpty {
                        Section {
                            ForEach(all.mine) { r in
                                HStack {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text("When \(r.name) \(r.does)")
                                        if !r.on { Text(r.waits ? "Waiting for \(r.name)'s yes" : "Off").font(.footnote).foregroundStyle(.secondary) }
                                    }
                                    Spacer()
                                    Button("Stop", role: .destructive) { end(r) }.buttonStyle(.borderless)
                                        .accessibilityLabel("Stop telling me when \(r.name) \(r.does)").accessibilityIdentifier("endAlert-\(r.id)")
                                }
                            }
                        } header: { Text("You're told") }
                    }
                    if !all.can.isEmpty { add(all) }
                    if all.news.isEmpty, all.of_me.isEmpty, all.mine.isEmpty, all.can.isEmpty { Section { Text("There's nothing here.") } }
                } else if location.note == nil { Section { ProgressView() } }
                if let note = location.note { Section { Label(note, systemImage: "info.circle").accessibilityIdentifier("alertNote") } }
            }
            .navigationTitle("Alerts")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
            .task {
                all = await location.change(MapAsk(what: "alerts"))
                await location.read(all?.news.filter(\.new).map(\.id) ?? [])
            }
        }
    }

    @ViewBuilder
    private func add(_ all: MapAlerts) -> some View {
        Section {
            if places.isEmpty { Text("Add a place on the map first. Then you can be told when somebody gets there, or leaves.") } else {
                Picker("Who", selection: $about) {
                    Text("Choose").tag("")
                    ForEach(all.can) { Text($0.name).tag($0.id) }
                }
                Picker("When they", selection: $when) {
                    Text("Get to").tag("came")
                    Text("Leave").tag("left")
                }
                Picker("Where", selection: $place) {
                    Text("Choose").tag("")
                    ForEach(places) { Text($0.name).tag($0.id) }
                }
                Button("Tell me") {
                    Task {
                        guard let got: MapAlerts = await location.change(MapAsk(what: "add_alert", place: place, about: about, when: when)) else { return }
                        (self.all, about, place) = (got, "", "")
                    }
                }
                .disabled(about.isEmpty || place.isEmpty || location.busy)
                .accessibilityIdentifier("addAlert")
            }
        } header: { Text("Be told about somebody") } footer: { Text("A grown-up is asked first, and it's off until they say yes. A child sees who's told about them.") }
    }

    private func end(_ r: MapAlerts.Row) {
        location.endAlert(r.id)
        all = all.map { MapAlerts(mine: $0.mine.filter { $0.id != r.id }, of_me: $0.of_me, can: $0.can, me: $0.me, news: $0.news) }
    }
}

/// Who's told when they get somewhere, and for a grown-up, the yes and the stop.
private struct AboutMe: View {
    @ObservedObject var location: LocationSync
    let all: MapAlerts
    let now: (MapAlerts) -> Void

    var body: some View {
        ForEach(all.of_me) { r in
            VStack(alignment: .leading, spacing: 8) {
                Text(r.waits && r.mark != nil ? "\(r.name) asks to be told when you \(r.do_)." : r.on ? "\(r.name) is told when you \(r.do_)."
                     : "\(r.name) asked to be told when you \(r.do_). It's off.")
                if r.mark != nil {
                    HStack(spacing: 24) {
                        if !r.on {
                            Button("Yes, tell them") { Task { if let got = await location.agree(to: r, all.me) { now(got) } } }.accessibilityIdentifier("yesAlert-\(r.id)")
                        }
                        if r.on || r.waits {
                            Button(r.on ? "Stop" : "No", role: .destructive) { no(r) }.accessibilityIdentifier("noAlert-\(r.id)")
                        }
                    }
                    .buttonStyle(.borderless)
                    .disabled(location.busy)
                }
            }
        }
    }

    private func no(_ r: MapAlerts.Row) {
        location.endAlert(r.id)
        now(MapAlerts(mine: all.mine, of_me: all.of_me.map { $0.id == r.id ? .init(id: r.id, name: r.name, place: r.place, when: r.when, state: "off", mark: r.mark) : $0 },
                      can: all.can, me: all.me, news: all.news))
    }
}

/// On a child's own page: they see who's told about them.
struct ToldAboutThem: View {
    @ObservedObject var location: LocationSync
    @State private var all: MapAlerts?

    var body: some View {
        Group {
            if let all {
                if all.of_me.contains(where: \.on) { ForEach(all.of_me.filter(\.on)) { r in Text("\(r.name), when you \(r.do_)") } } else { Text("Nobody") }
            } else { Text("Your Mac hasn't said yet").foregroundStyle(.secondary) }
        }
        .task { all = await location.change(MapAsk(what: "alerts")) }
    }
}
