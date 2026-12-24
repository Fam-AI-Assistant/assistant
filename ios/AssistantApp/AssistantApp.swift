// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// The app's parts, one of each. Siri and the Action Button use them with no
/// screen up, so they don't belong to it.
@MainActor
final class Parts {
    static let shared = Parts()

    let settings: SettingsStore
    let recorder = AudioRecorder()
    let conversation: Conversation
    let inbox: Inbox
    let surface: Surface
    let push: PushManager
    let free: FreeAlerts
    let jobs: JobCards
    let handsFree: HandsFreeController
    let location: LocationSync
    var siri: SiriAsk { SiriAsk(settings: settings, talk: conversation, push: push) }

    private init() {
        FreshInstall.runOnce()                // before anything can read the key
        #if DEBUG && targetEnvironment(simulator)
        let madeUp = MadeUpMac.asked          // the screen tests
        settings = madeUp ?? SettingsStore()
        let (notices, ringer) = madeUp == nil ? (Notices.live, Ringer.live) : (MadeUpMac.notices, MadeUpMac.ringer)
        let store = madeUp == nil ? nil : PendingStore(file: nil)
        location = madeUp == nil ? LocationSync(settings: settings, spot: ApplesWhereabouts()) : MadeUpMac.location(settings)
        #else
        settings = SettingsStore()
        let notices = Notices.live, ringer = Ringer.live, store: PendingStore? = nil
        location = LocationSync(settings: settings, spot: ApplesWhereabouts())
        #endif
        conversation = Conversation(settings: settings, microphone: recorder, ears: EarSpeaker(), store: store)
        inbox = Inbox(settings: settings)
        surface = Surface(settings: settings, inbox: inbox)
        push = PushManager(settings: settings, inbox: inbox, notices: notices)
        free = FreeAlerts(settings: settings, inbox: inbox, ringer: ringer)
        jobs = JobCards(settings: settings)
        handsFree = HandsFreeController(settings: settings, talk: conversation, mic: OpenMic(), phone: .live(notices))
        conversation.news = { [inbox, jobs] feed in
            inbox.took(feed)
            Task { await jobs.took(feed.working) }
        }
        conversation.wasPrivate = { [location] in Task { await location.refresh() } }      // it may have stopped at a word of theirs
        location.offers = { [surface] in if surface.mapOffered != $0 { surface.mapOffered = $0 } }
        location.isClear = { [conversation, surface] in
            surface.cover == nil && surface.top == nil && conversation.asking == nil && conversation.mic == .shut && !conversation.isOn && conversation.onScreen
        }
        free.alsoWakes = { [location] in await location.woke() }
        free.isShowing = { [push] in push.isShowing }
        push.isUp = { [surface] in surface.top?.what == "messages" && surface.cover == nil }
        push.hush = { [conversation] in conversation.mic != .shut }
        push.open = { [surface, inbox, location] about in
            let covered = surface.cover != nil || location.mapSheet != nil
            surface.bringForward()
            (location.sheet, location.mapSheet) = (nil, nil)
            switch about {
            case .message(let id): surface.openMessages(at: id)
            case .answer: surface.go(home: false)
            case .job: surface.open(.jobs)
            case .reminder(let key):
                inbox.openedReminder(key)
                surface.openMessages(reminder: key)
            case .sharing:
                Task {
                    if covered { try? await Task.sleep(nanoseconds: 700_000_000) }        // iOS drops a sheet that comes while another is going
                    location.sheet = .sharing
                }
            }
        }
    }
}

@main
struct AssistantApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    private let parts = Parts.shared

    var body: some Scene {
        WindowGroup {
            ContentView(settings: parts.settings, conversation: parts.conversation, surface: parts.surface, recorder: parts.recorder, push: parts.push, free: parts.free,
                        handsFree: parts.handsFree, location: parts.location)
        }
    }
}
