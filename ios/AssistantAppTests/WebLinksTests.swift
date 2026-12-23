// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

final class WebLinksTests: XCTestCase {
    func testWhereAnAddressBeginsAndEnds() {
        for (words, is_) in [
            ("It's at https://example.com/a?b=c&d=1#part.", ["https://example.com/a?b=c&d=1#part"]),
            ("www.example.com, or HTTP://Example.com/", ["https://www.example.com", "HTTP://Example.com/"]),
            ("(see https://example.com/a_(b)) and \u{201C}https://example.com/q\u{201D}", ["https://example.com/a_(b)", "https://example.com/q"]),
            ("**https://example.com/bold**, https://example.com/one\u{2014}two", ["https://example.com/bold", "https://example.com/one"]),
            ("https://example.com/cut-sho... and https://example.com/cut\u{2026}", []),
            ("[Your bank](https://example.com/x)", ["https://example.com/x"]),
            ("mail sam@www.example.com or tel:5550100, javascript:alert(1), example.com", []),
            ("https://user@example.com https://example.com:pw@evil.test https://localhost/ https://.com", []),
            ("https://ex\u{430}mple.com/ is not what it looks like", []),
            ("https://example.com/\u{202E}moc.knab", []),
            ("nothing here", []),
        ] {
            XCTAssertEqual(WebLinks.find(in: words).map(\.url.absoluteString), is_, words)
        }
        XCTAssertEqual(WebLinks.find(in: "https://example.com/" + String(repeating: "a", count: 2000)).count, 0)
    }

    func testTheWordsStayAndOnlyTheNumberIsInTheLink() {
        let words = "First https://example.com/a, then https://example.com/b."
        let drawn = WebLinks.marked(words)
        XCTAssertEqual(String(drawn.characters), words)
        let links = drawn.runs.compactMap(\.link)
        XCTAssertEqual(links.map(\.absoluteString), ["assistant-link:0", "assistant-link:1"])
        XCTAssertEqual(links.compactMap { WebLinks.target($0, in: words)?.absoluteString }, ["https://example.com/a", "https://example.com/b"])
        for bad in ["assistant-link:2", "assistant-link:-1", "https://example.com/c"] { XCTAssertNil(WebLinks.target(URL(string: bad)!, in: words)) }
    }
}
