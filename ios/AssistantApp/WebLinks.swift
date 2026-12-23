// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// Web addresses written out in the conversation, so they can be tapped.
///
/// The words can come from an email or a web page, so only an address itself is
/// a link, exactly as it's written: "[Your bank](https://...)" shows as it was
/// typed. Nothing loads without a tap, and a tap opens the app's own browser,
/// which asks the Mac first (Browser.swift).
enum WebLinks {
    struct Found: Equatable { let range: Range<String.Index>; let url: URL }

    static let longest = 2000

    /// From the start of a word to a space, or to a character no address is written with.
    private static let pattern = try! NSRegularExpression(
        pattern: "(?<![A-Za-z0-9@./:_%-])(?:https?://|www\\.)[^\\s<>\\[\\]{}|\\\\^`\"\u{201C}\u{201D}\u{2018}\u{2019}\u{AB}\u{BB}]+", options: [.caseInsensitive])

    /// Characters that turn words round or hide in them, so that one address
    /// could read as another. Words with any of those have no links.
    private static func turnsWords(_ c: Unicode.Scalar) -> Bool {
        [0x061C, 0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x2060, 0xFEFF].contains(c.value)
            || (0x202A...0x202E).contains(c.value) || (0x2066...0x2069).contains(c.value)
    }

    static func find(in words: String) -> [Found] {
        guard words.contains("://") || words.range(of: "www.", options: .caseInsensitive) != nil,
              !words.unicodeScalars.contains(where: turnsWords) else { return [] }
        return pattern.matches(in: words, range: NSRange(words.startIndex..., in: words)).compactMap { m in
            guard let r = Range(m.range, in: words), let end = end(of: words[r]), let url = address(String(words[r.lowerBound..<end])) else { return nil }
            return Found(range: r.lowerBound..<end, url: url)
        }
    }

    /// Where the address really ends, before the sentence's own punctuation. Nil
    /// for one that was cut short: it would open some other page.
    private static func end(of run: Substring) -> String.Index? {
        var s = run
        if let cut = s.firstIndex(where: { "\u{2013}\u{2014}\u{2026}".contains($0) }) {
            if s[cut] == "\u{2026}" { return nil }
            s = s[..<cut]
        }
        if s.hasSuffix("...") { return nil }
        while let last = s.last {
            let extra = last == ")" && s.filter { $0 == ")" }.count > s.filter { $0 == "(" }.count
            guard extra || ".,;:!?'*".contains(last) else { break }
            s.removeLast()
        }
        return s.endIndex
    }

    /// Only http and https, a site's name in plain letters, and no sign-in or
    /// second name built into it.
    static func address(_ written: String) -> URL? {
        guard written.count <= longest, written.allSatisfy(\.isASCII) else { return nil }
        let whole = written.lowercased().hasPrefix("www.") ? "https://" + written : written
        guard let c = URLComponents(string: whole), let url = c.url, url.absoluteString == whole, ["http", "https"].contains(c.scheme?.lowercased()),
              c.user == nil, c.password == nil, let host = c.percentEncodedHost, host.contains("."), !host.hasPrefix("."),
              host.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "." || $0 == "-" }) else { return nil }
        return url
    }

    /// A drawn link holds only its number, never the address, so nothing but this app can open it.
    static let scheme = "assistant-link"

    static func target(_ tapped: URL, in words: String) -> URL? {
        guard tapped.scheme == scheme, let n = Int(tapped.absoluteString.dropFirst(scheme.count + 1)) else { return nil }
        let all = find(in: words)
        return all.indices.contains(n) ? all[n].url : nil
    }

    static func marked(_ words: String) -> AttributedString {
        var out = AttributedString(), at = words.startIndex
        for (n, f) in find(in: words).enumerated() {
            out += AttributedString(String(words[at..<f.range.lowerBound]))
            var link = AttributedString(String(words[f.range]))
            link.link = URL(string: "\(scheme):\(n)")
            link.underlineStyle = .single
            out += link
            at = f.range.upperBound
        }
        return out + AttributedString(String(words[at...]))
    }
}

/// Words whose addresses can be tapped, when there's a browser to open them in.
struct LinkedWords: View {
    let words: String
    let open: ((URL) -> Void)?

    var body: some View {
        if let open {
            Text(WebLinks.marked(words)).environment(\.openURL, OpenURLAction { tapped in
                if let url = WebLinks.target(tapped, in: words) { open(url) }
                return .handled
            })
        } else {
            Text(words)
        }
    }
}
