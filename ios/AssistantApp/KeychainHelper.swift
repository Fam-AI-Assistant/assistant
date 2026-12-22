// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation
import Security

/// The one thing this app keeps in the phone's Keychain (SettingsStore's Held):
/// which Mac it's paired with, and its own key, sealed by the phone's security chip.
///
/// "After first unlock", so the app can still sign a request when iOS wakes it
/// with the phone locked. "This device only", so it's on no other device, and
/// no use in a backup put on one.
enum KeychainHelper {
    /// "Nothing there" and "can't be read right now" are never mixed up: before
    /// a phone's first unlock after it starts, it's the second.
    enum Found: Equatable {
        case item(Data)
        case nothing
        case cantTell
    }

    static let service = "assistant"

    private static func query(_ name: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: name]
    }

    static func read(_ name: String) -> Found {
        var ask = query(name)
        ask[kSecReturnData as String] = true
        ask[kSecMatchLimit as String] = kSecMatchLimitOne
        var got: AnyObject?
        switch SecItemCopyMatching(ask as CFDictionary, &got) {
        case errSecSuccess: return (got as? Data).map(Found.item) ?? .cantTell
        case errSecItemNotFound: return .nothing
        default: return .cantTell
        }
    }

    /// Whether it was saved. What was there before stays if it wasn't.
    static func write(_ data: Data, _ name: String) -> Bool {
        let now: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]
        let status = SecItemUpdate(query(name) as CFDictionary, now as CFDictionary)
        guard status == errSecItemNotFound else { return status == errSecSuccess }
        return SecItemAdd(query(name).merging(now) { $1 } as CFDictionary, nil) == errSecSuccess
    }

    /// Whether it's gone, or was never there.
    static func delete(_ name: String) -> Bool {
        let status = SecItemDelete(query(name) as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }
}
