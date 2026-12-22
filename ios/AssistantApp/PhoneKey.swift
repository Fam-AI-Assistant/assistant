// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import CryptoKit
import Foundation
import Security

/// This phone's own key. It's made in the phone's security chip and can't leave
/// it: what's saved is sealed by that chip and no use anywhere else. The Mac
/// gets the public half once, when the phone is paired, and every request after
/// that is signed (the Mac's side is assistant/devices.py, and the two have to
/// match letter for letter).
struct PhoneKey {
    /// The public half as the Mac wants it: the 65 bytes of the point.
    let point: Data
    /// What to keep so the same key can be used again.
    let saved: Data
    /// ECDSA on P-256 over the SHA-256, in DER.
    let sign: (Data) throws -> Data

    struct NoChip: Error {}

    /// A new one, usable whenever the phone has been unlocked since it started.
    static func make() throws -> PhoneKey {
        guard SecureEnclave.isAvailable,
              let rule = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                                                         .privateKeyUsage, nil) else { throw NoChip() }
        return PhoneKey(try SecureEnclave.P256.Signing.PrivateKey(accessControl: rule))
    }

    /// The one that was saved. Throws on any phone but the one that made it.
    init(saved: Data) throws {
        self.init(try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: saved))
    }

    private init(_ key: SecureEnclave.P256.Signing.PrivateKey) {
        self.init(point: key.publicKey.x963Representation, saved: key.dataRepresentation,
                  sign: { try key.signature(for: $0).derRepresentation })
    }

    init(point: Data, saved: Data, sign: @escaping (Data) throws -> Data) {
        self.point = point
        self.saved = saved
        self.sign = sign
    }

    /// The key as it's sent, once.
    var sent: String { point.base64EncodedString() }

    /// The Mac's name for this phone, worked out from the key.
    var id: String { String(PhoneKey.hex(SHA256.hash(data: point)).prefix(20)) }

    /// The four digits both screens show while it's being paired.
    func digits(code: String) -> String {
        let first = SHA256.hash(data: Data("\(code)\n\(sent)".utf8)).prefix(4)
        return String(format: "%04d", Int(first.reduce(UInt32(0)) { $0 << 8 | UInt32($1) } % 10000))
    }

    /// The six lines that are signed. `path` has everything after a "?" too.
    static func words(method: String, path: String, body: Data, at: String, once: String) -> Data {
        Data(["assistant-phone-1", method, path, hex(SHA256.hash(data: body)), at, once].joined(separator: "\n").utf8)
    }

    /// The four headers a signed request carries.
    func headers(method: String, path: String, body: Data, now: Date, once: String = PhoneKey.once()) throws -> [String: String] {
        let at = String(Int(now.timeIntervalSince1970))
        let signed = try sign(PhoneKey.words(method: method, path: path, body: body, at: at, once: once))
        return ["X-Phone": id, "X-Phone-Time": at, "X-Phone-Once": once, "X-Phone-Signature": signed.base64EncodedString()]
    }

    /// 16 random bytes, in base64url with no "=".
    static func once() -> String {
        Data((0..<16).map { _ in UInt8.random(in: .min ... .max) }).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    private static func hex<D: Sequence>(_ bytes: D) -> String where D.Element == UInt8 {
        bytes.map { String(format: "%02x", $0) }.joined()
    }
}
