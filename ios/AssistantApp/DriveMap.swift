// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import MapKit
import SwiftUI

/// A drive that's over, as assistant/live_drive.py tells it. In memory only, and gone from it when the app is left.
struct MapDrive: Decodable, Hashable, Identifiable {
    let id: String
    /// When, in seconds.
    let began, ended: Double
    let metres: Double
    /// The fastest, in meters a second.
    let top: Double
    /// Where it went. Only when one is asked for by itself.
    var line: [[Double]]?
}

struct MapDrives: Decodable { let drives: [MapDrive] }
struct OneDrive: Decodable { let drive: MapDrive? }

/// A drive in numbers. Never how well it was driven, and nothing says anybody drove too fast.
enum DriveWords {
    static func speed(_ metersASecond: Double, _ locale: Locale = .autoupdatingCurrent) -> String {
        Measurement(value: metersASecond, unit: UnitSpeed.metersPerSecond)
            .formatted(.measurement(width: .abbreviated, usage: .general, numberFormatStyle: .number.precision(.fractionLength(0))).locale(locale))
    }

    static func far(_ meters: Double, _ locale: Locale = .autoupdatingCurrent) -> String {
        Measurement(value: meters, unit: UnitLength.meters).formatted(.measurement(width: .wide, usage: .road).locale(locale))
    }

    static func when(_ d: MapDrive, now: Date = Date()) -> String {
        let from = Date(timeIntervalSince1970: d.began), to = Date(timeIntervalSince1970: d.ended).formatted(date: .omitted, time: .shortened)
        let day = Calendar.current.isDate(from, inSameDayAs: now) ? "" : from.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day()) + ", "
        return "\(day)\(from.formatted(date: .omitted, time: .shortened)) to \(to)"       // with the date: they're kept for up to a month
    }

    static func numbers(_ d: MapDrive, _ locale: Locale = .autoupdatingCurrent) -> String {
        let minutes = max(1, Int(((d.ended - d.began) / 60).rounded()))
        return "\(far(d.metres, locale)) in \(minutes) minute\(minutes == 1 ? "" : "s")." + (d.top > 0 ? " The fastest was \(speed(d.top, locale))." : "")
    }
}

/// Somebody's drives of the last days, and one of them on a map.
struct DrivesPage: View {
    @ObservedObject var location: LocationSync
    let people: [MapPage.Person]
    @Environment(\.dismiss) private var dismiss
    @State private var who = ""
    @State private var drives: [MapDrive]?
    @State private var open: [MapDrive] = []
    @State private var round = 0

    private struct Asks: Equatable { let who: String, round: Int }

    var body: some View {
        NavigationStack(path: $open) {
            Form {
                if people.count > 1 {
                    Section { Picker("Whose", selection: $who) { ForEach(people) { Text($0.me ? "\($0.name) (you)" : $0.name).tag($0.id) } }.accessibilityIdentifier("whoseDrives") }
                }
                Section {
                    if let drives {
                        if drives.isEmpty { Text("There are no drives to show.").accessibilityIdentifier("noDrives") }
                        ForEach(drives) { d in
                            NavigationLink(value: d) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(DriveWords.when(d)).font(.headline)
                                    Text(DriveWords.numbers(d)).font(.subheadline).foregroundStyle(.secondary)
                                }
                            }
                            .accessibilityIdentifier("drive-\(d.id)")
                        }
                    } else if location.note == nil { ProgressView() }
                } footer: { Text(DrivesPage.about(location.how?.card.days ?? 0)) }
                if let note = location.note {
                    Section {
                        Label(note, systemImage: "info.circle")
                        if drives == nil { Button("Try again") { round += 1 } }
                    }
                }
            }
            .navigationTitle("Drives")
            .navigationBarTitleDisplayMode(.inline)
            .navigationDestination(for: MapDrive.self) { DrivePage(location: location, who: who, drive: $0) }
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .onAppear { if who.isEmpty { who = (people.first { $0.me } ?? people.first)?.id ?? "" } }
        .task(id: Asks(who: who, round: round)) {
            guard !who.isEmpty else { return }
            drives = nil
            let got: MapDrives? = await location.tell(MapAsk(what: "drives", who: who))
            if !Task.isCancelled { drives = got?.drives }
        }
        // Where somebody went doesn't stay in the phone. It's asked for again.
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didEnterBackgroundNotification)) { _ in (open, drives) = ([], nil) }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.willEnterForegroundNotification)) { _ in round += 1 }
    }

    static func about(_ days: Int) -> String {
        "A drive shows here ten minutes after it ends" + (days > 0 ? ", for \(SharingWords.days(days)) at most" : "")
            + ". Its first stretch is often missing. A phone can't tell who's driving from who's riding along."
    }
}

private struct DrivePage: View {
    @ObservedObject var location: LocationSync
    let who: String
    let drive: MapDrive
    @State private var line: [CLLocationCoordinate2D]?
    @State private var gone = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Group {
                if let line { LineOnMap(line: line) } else if gone { Text(location.note ?? "That drive isn't here any more.").padding() } else { ProgressView() }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .accessibilityHidden(line != nil)
            Divider()
            VStack(alignment: .leading, spacing: 4) {
                Text(DriveWords.when(drive)).font(.headline)
                Text(DriveWords.numbers(drive))
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("driveNumbers")
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding()
        }
        .navigationTitle("A drive")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            let got: OneDrive? = await location.tell(MapAsk(what: "drive", who: who, drive: drive.id))
            guard !Task.isCancelled else { return }
            line = got?.drive?.line.map(LineOnMap.spots)
            gone = line == nil
        }
    }
}

/// Where a drive went, green where it began and red where it ended.
struct LineOnMap: UIViewRepresentable {
    let line: [CLLocationCoordinate2D]

    /// The Mac's own pairs, and none that isn't somewhere.
    static func spots(_ line: [[Double]]) -> [CLLocationCoordinate2D] {
        line.compactMap { $0.count == 2 ? CLLocationCoordinate2D(latitude: $0[0], longitude: $0[1]) : nil }.filter(CLLocationCoordinate2DIsValid)
    }

    static func drawn(_ line: MKPolyline) -> MKOverlayRenderer {
        let r = MKPolylineRenderer(polyline: line)
        (r.strokeColor, r.lineWidth, r.lineJoin, r.lineCap) = (.systemBlue, 5, .round, .round)
        return r
    }

    final class Hand: NSObject, MKMapViewDelegate {
        func mapView(_ map: MKMapView, rendererFor it: MKOverlay) -> MKOverlayRenderer { (it as? MKPolyline).map(LineOnMap.drawn) ?? MKOverlayRenderer(overlay: it) }

        func mapView(_ map: MKMapView, viewFor it: MKAnnotation) -> MKAnnotationView? {
            let v = MKMarkerAnnotationView(annotation: it, reuseIdentifier: nil), first = it.title == "Began"
            (v.markerTintColor, v.glyphImage, v.displayPriority) = (first ? .systemGreen : .systemRed, UIImage(systemName: first ? "car.fill" : "flag.checkered"), .required)
            return v
        }
    }

    func makeCoordinator() -> Hand { Hand() }

    func makeUIView(context: Context) -> MKMapView {
        let map = MKMapView()
        (map.delegate, map.isPitchEnabled) = (context.coordinator, false)
        guard let first = line.first, let last = line.last else { return map }
        let all = MKPolyline(coordinates: line, count: line.count)
        map.addOverlay(all)
        for (name, at) in [("Began", first), ("Ended", last)] {
            let pin = MKPointAnnotation()
            (pin.title, pin.coordinate) = (name, at)
            map.addAnnotation(pin)
        }
        map.setVisibleMapRect(all.boundingMapRect, edgePadding: .init(top: 70, left: 50, bottom: 40, right: 50), animated: false)
        return map
    }

    func updateUIView(_: MKMapView, context _: Context) {}
}
