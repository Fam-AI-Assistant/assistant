// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation
import WebKit

/// The rules of the browser inside the app. The pages load here, on the phone;
/// the Mac says which may (assistant/phone_browser.py). It's asked before every
/// page, redirect, new window and frame, and anything but its yes is a no.
enum Browser {
    enum Kind: String { case page, redirect, window, frame, link, app }
    /// Who is going there.
    enum Driver: String { case person, assistant }

    /// What the Mac says of an address.
    struct Verdict: Decodable, Equatable {
        var ok = false
        /// The address to use, which can be a tidier one than was asked about.
        var url: String?
        var why: String?
        /// The browser shuts altogether.
        var close: Bool?
    }

    static func isWeb(_ url: URL) -> Bool { ["http", "https"].contains(url.scheme?.lowercased()) }

    /// An address without its last part, which only says where on the page.
    static func base(_ url: URL) -> String { String(url.absoluteString.prefix { $0 != "#" }) }

    /// The Mac's address for one, with the part after the # it was asked for with.
    static func address(_ said: String, from asked: String) -> URL? {
        guard let i = asked.firstIndex(of: "#"), !said.contains("#") else { return URL(string: said) }
        return URL(string: said + asked[i...])
    }

    /// Whether the Mac's yes was for this very address. A tidied name counts as the same.
    static func isSame(_ said: String, _ url: URL) -> Bool {
        guard let a = URLComponents(string: said), let b = URLComponents(url: url, resolvingAgainstBaseURL: true) else { return false }
        func parts(_ c: URLComponents) -> [String?] {
            [c.scheme?.lowercased(), c.percentEncodedHost?.lowercased(), c.port == 443 ? nil : c.port.map(String.init),
             c.percentEncodedPath.isEmpty ? "/" : c.percentEncodedPath, c.percentEncodedQuery ?? ""]
        }
        return parts(a) == parts(b)
    }

    /// What they typed at the top: a site's address, or words to look for.
    static func typed(_ words: String) -> String? {
        let words = words.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !words.isEmpty else { return nil }
        let whole = words.range(of: "^https?://", options: [.regularExpression, .caseInsensitive]) != nil ? words : "https://" + words
        if !words.contains(where: \.isWhitespace), let host = URLComponents(string: whole)?.host,
           host.range(of: "\\.[a-z][a-z0-9-]+$", options: [.regularExpression, .caseInsensitive]) != nil { return whole }
        var search = URLComponents(string: "https://www.google.com/search")!
        search.queryItems = [URLQueryItem(name: "q", value: words)]
        search.percentEncodedQuery = search.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        return search.string
    }

    /// What came of one thing the assistant wanted done: why not, or the page as it is now.
    struct Answer {
        var why: String?
        var page: [String: Any]?

        static func no(_ why: String) -> Answer { Answer(why: why) }
    }
}

extension BridgeClient {
    /// POST /browser/check
    func mayOpen(_ url: String, _ kind: Browser.Kind, _ driver: Browser.Driver) async throws -> Browser.Verdict {
        try read(try await ask("POST", "/browser/check", body: try JSONEncoder().encode(["url": url, "kind": kind.rawValue, "driver": driver.rawValue]), timeout: 15))
    }

    /// GET /browser/blocking: what a page may never load inside itself, as WebKit takes it. Nil when it's what they `have`.
    func blocking(have: String?) async throws -> (mark: String, rules: String)? {
        let data = try await ask("GET", "/browser/blocking", query: have.map { [("have", $0)] } ?? [])
        guard let got = try? JSONSerialization.jsonObject(with: data) as? [String: Any], let mark = got["mark"] as? String else { throw DoorError.trouble }
        if got["same"] as? Bool == true, mark == have { return nil }
        guard let rules = got["rules"] as? [Any], let text = try? JSONSerialization.data(withJSONObject: rules) else { throw DoorError.trouble }
        return (mark, String(decoding: text, as: UTF8.self))
    }

    /// POST /browser/closed: no page is open here any more.
    func closedBrowser() async throws { _ = try await ask("POST", "/browser/closed", timeout: 10) }

    /// POST /screen, for something done in the browser.
    func did(_ id: String, _ how: Browser.Answer) async throws {
        var said: [String: Any] = ["id": id, "ok": how.why == nil, "why": how.why ?? ""]
        if let page = how.page { said["page"] = page }
        _ = try await ask("POST", "/screen", body: try JSONSerialization.data(withJSONObject: said))
    }
}

/// The Mac's list of what no page may load inside itself. It's in place before
/// any page is, and without it there's no browser.
@MainActor
final class BrowserRules {
    private static let name = "blocking"
    private var held: (mark: String, list: WKContentRuleList)?

    func list(_ client: BridgeClient) async throws -> WKContentRuleList {
        guard let new = try await client.blocking(have: held?.mark) else {
            guard let held else { throw DoorError.trouble }
            return held.list
        }
        let list = try await BrowserRules.made(new.rules)
        held = (new.mark, list)
        return list
    }

    static func made(_ rules: String) async throws -> WKContentRuleList {
        guard let list = try? await WKContentRuleListStore.default()?.compileContentRuleList(forIdentifier: name, encodedContentRuleList: rules) else { throw DoorError.trouble }
        return list
    }

    func forget() {
        held = nil
        WKContentRuleListStore.default()?.removeContentRuleList(forIdentifier: BrowserRules.name) { _ in }
    }
}
