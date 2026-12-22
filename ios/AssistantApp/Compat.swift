// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI
import UIKit

// The app runs on iOS 16.4 and later. What newer versions do better or
// differently is settled here, once.

extension View {
    /// Something changed, and to what. On iOS 16 an action still sees the view
    /// as it was before, so one that needs the new value takes it from here.
    @ViewBuilder
    func onChangeValue<V: Equatable>(of value: V, perform action: @escaping (V) -> Void) -> some View {
        if #available(iOS 17.0, *) {
            onChange(of: value) { _, new in action(new) }
        } else {
            onChange(of: value) { new in action(new) }
        }
    }

    /// The app has come on screen, or is leaving it.
    func onAppActive(_ action: @escaping (Bool) -> Void) -> some View {
        onReceive(NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)) { _ in action(true) }
            .onReceive(NotificationCenter.default.publisher(for: UIApplication.willResignActiveNotification)) { _ in action(false) }
    }

    /// On an iPad, a sheet the size of a page instead of the small default.
    @ViewBuilder
    func padPageSheet() -> some View {
        if #available(iOS 18.0, *) {
            if UIDevice.current.userInterfaceIdiom == .pad { presentationSizing(.page) } else { self }
        } else {
            self
        }
    }
}
