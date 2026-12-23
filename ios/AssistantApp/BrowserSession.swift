// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import SwiftUI
import WebKit

/// The browser while it's open: one page at a time, and the assistant's hand on
/// it. Nothing of it is kept: closed, every sign-in and cookie is gone.
///
/// No page loads by its own word. WebKit asks here before each one, and the
/// answer waits for the Mac's. A link to another site is stopped and loaded
/// from here instead, or iOS might open that site's own app.
@MainActor
final class BrowserSession: NSObject, ObservableObject {
    typealias Ask = (String, Browser.Kind, Browser.Driver) async -> Browser.Verdict

    @Published private(set) var site = ""
    @Published private(set) var progress: Double?
    @Published private(set) var canGoBack = false
    @Published private(set) var canGoForward = false
    /// One line about what didn't open, until the next thing does.
    @Published private(set) var note: String?
    /// The assistant is doing something on the page.
    @Published private(set) var helping = false
    /// Nothing has been opened yet.
    @Published private(set) var blank = true
    /// What the page itself is asking them, in a box of its own.
    @Published private(set) var question: Question?

    struct Question {
        let words: String
        /// It can be said no to, not only seen.
        let isAsked: Bool
        fileprivate let answer: (Bool) -> Void
    }

    let web: WKWebView
    /// The Mac wants the browser shut, and says why.
    var shuts: ((String) -> Void)?

    /// How long a page may take before it's read as it is, the Mac's check of it included.
    /// The Mac waits 25 seconds, and 10 for a look.
    static let loadsIn: TimeInterval = 17, looksIn: TimeInterval = 3
    /// This many boxes from one page, and it gets no more.
    static let boxesMost = 5
    /// This soon after a finger was on the page, it's theirs.
    static let theirs: TimeInterval = 2
    static let hopsMost = 20

    private let ask: Ask
    private let load: @MainActor (WKWebView, URLRequest) -> Void
    private let finger = FingerWatch()
    private var watches: Set<AnyCancellable> = []
    private var over = false
    /// The page that's there.
    private var at: URL?
    /// The one address that may load without being asked about again: it just was.
    private var approved: String?
    /// The site the page's answer has to come from.
    private var allowed: String?
    /// Goes up with each page that's opened from here, so a slower one before it is dropped.
    private var round = 0
    private var hops = 0
    /// Questions the Mac hasn't answered yet.
    private var pending = 0
    /// From a page's first byte asked for until it's there.
    private var under = false
    private var arrived = false
    /// The page that's on its way, and one that never came.
    private var coming: URL?, missed: URL?
    private var boxes = 0
    private var failure: String?
    /// What the Mac said of the frames in this page.
    private var frames: [String: Bool] = [:]

    init(rules: WKContentRuleList?, load: @escaping @MainActor (WKWebView, URLRequest) -> Void = { $0.load($1) }, ask: @escaping Ask) {
        let c = WKWebViewConfiguration()
        c.websiteDataStore = .nonPersistent()
        if let rules { c.userContentController.add(rules) }
        c.userContentController.addUserScript(WKUserScript(source: BrowserDriverScript.noPlace, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        c.preferences.javaScriptCanOpenWindowsAutomatically = false
        c.allowsInlineMediaPlayback = true
        c.mediaTypesRequiringUserActionForPlayback = .all
        c.dataDetectorTypes = []
        // Said as Safari says it, or some sites give an app's browser a lesser page.
        let v = UIDevice.current.systemVersion.split(separator: ".").prefix(2).joined(separator: ".")
        c.applicationNameForUserAgent = UIDevice.current.userInterfaceIdiom == .pad ? "Version/\(v) Safari/605.1.15" : "Version/\(v) Mobile/15E148 Safari/604.1"
        web = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 600), configuration: c)
        (self.ask, self.load) = (ask, load)
        super.init()
        (web.navigationDelegate, web.uiDelegate) = (self, self)
        web.allowsLinkPreview = false
        web.allowsBackForwardNavigationGestures = true
        web.addGestureRecognizer(finger)
        web.publisher(for: \.canGoBack).sink { [weak self] in self?.canGoBack = $0 }.store(in: &watches)
        web.publisher(for: \.canGoForward).sink { [weak self] in self?.canGoForward = $0 }.store(in: &watches)
        web.publisher(for: \.estimatedProgress).combineLatest(web.publisher(for: \.isLoading))
            .sink { [weak self] in self?.progress = $1 ? $0 : nil }.store(in: &watches)
        web.publisher(for: \.url).sink { [weak self] in if let self, !self.under { self.isAt($0) } }.store(in: &watches)
    }

    /// Shut: nothing of the page is left running.
    func end() {
        guard !over else { return }
        over = true
        round += 1
        watches = []
        answer(false)
        web.stopLoading()
        (web.navigationDelegate, web.uiDelegate) = (nil, nil)
        web.removeFromSuperview()
        web.loadHTMLString("", baseURL: nil)
    }

    private var driver: Browser.Driver { helping ? .assistant : .person }

    private func isAt(_ url: URL?) {
        guard let url, Browser.isWeb(url) else { return }
        at = url
        site = url.host.map { $0.hasPrefix("www.") ? String($0.dropFirst(4)) : $0 } ?? ""
    }

    // MARK: going somewhere

    /// Opens a page. Why it won't, or nil once it has begun.
    @discardableResult
    func go(_ asked: String, _ kind: Browser.Kind = .page, by who: Browser.Driver? = nil) async -> String? {
        guard !over else { return "closed" }
        round += 1
        let mine = round
        (note, hops) = (nil, 0)
        pending += 1
        let said = await ask(asked, kind, who ?? driver)
        pending -= 1
        guard mine == round, !over else { return "failed" }
        guard isYes(said), let there = said.url.flatMap({ Browser.address($0, from: asked) }), there.scheme == "https" else {
            under = false
            return "blocked"
        }
        start(there)
        return nil
    }

    /// What they typed at the top.
    func go(typed words: String) {
        guard let there = Browser.typed(words) else { return }
        Task { await go(there, by: .person) }
    }

    private func start(_ url: URL) {
        // Another place on the page that's there: WebKit only goes to it, and never says it came.
        let stays = url.fragment != nil && at.map { Browser.base($0) == Browser.base(url) } == true
        (failure, arrived, blank, missed) = (nil, stays, false, nil)
        (approved, allowed, under, coming) = (stays ? nil : url.absoluteString, url.host?.lowercased(), !stays, url)
        load(web, URLRequest(url: url))
    }

    func back() { note = nil; web.goBack() }
    func forward() { note = nil; web.goForward() }

    /// Again: the one that never came, if there is one.
    func reload() {
        if let missed { Task { await go(missed.absoluteString, by: .person) } } else {
            note = nil
            web.reload()
        }
    }

    func stop() {
        round += 1                            // nor the one the Mac is still being asked about
        if under { missed = coming }
        under = false
        web.stopLoading()
    }

    /// What they said to the page's own box.
    func answer(_ yes: Bool) {
        guard let q = question else { return }
        question = nil
        q.answer(yes)
    }

    /// A page's box is for the person. While the assistant is on it, and after the first few, it's a no.
    private func asks(_ words: String, isAsked: Bool, _ answer: @escaping (Bool) -> Void) {
        boxes += 1
        guard !over, !helping, question == nil, boxes <= BrowserSession.boxesMost else { return answer(false) }
        question = Question(words: String(words.prefix(600)), isAsked: isAsked, answer: answer)
    }

    /// This page, in the phone's own browser.
    func openInSafari() async {
        guard let there = at else { return }
        let said = await ask(there.absoluteString, .app, .person)
        guard isYes(said, stops: false), let url = said.url.flatMap({ Browser.address($0, from: there.absoluteString) }) else { return }
        await UIApplication.shared.open(url)
    }

    /// Whether the Mac said yes, and what a no does.
    private func isYes(_ said: Browser.Verdict, stops: Bool = true) -> Bool {
        if said.ok, said.url != nil { return true }
        let why = said.why.flatMap { $0.isEmpty ? nil : $0 } ?? "it couldn't be checked"
        if stops { failure = "blocked" }
        note = "That stays closed: \(why)."
        if said.close == true { shuts?(why) }
        return false
    }

    private func refuse(_ words: String) { (failure, note) = ("blocked", words) }

    /// Whether the page may go there, by itself or because something on it was tapped.
    func mayGo(_ url: URL, isGet: Bool, tapped: Bool, isStep: Bool = false) async -> Bool {
        guard !over else { return false }
        guard Browser.isWeb(url) else {
            refuse("That opens something besides a web page, so it stays closed.")
            return false
        }
        if isGet, approved == url.absoluteString {
            approved = nil
            return true
        }
        if isGet, !under, url.fragment != nil, let at, Browser.base(at) == Browser.base(url) { return true }
        if isGet, tapped, url.host?.lowercased() != at?.host?.lowercased() {
            goSoon(url, .page)
            return false
        }
        hops += 1
        guard hops <= BrowserSession.hopsMost else {
            refuse("That page kept sending this one somewhere else.")
            return false
        }
        let mine = round, was = under
        under = true
        pending += 1
        let said = await ask(url.absoluteString, was && !isStep ? .redirect : .page, driver)
        pending -= 1
        guard mine == round, !over else { return false }
        guard isYes(said), let there = said.url else {
            under = false
            return false
        }
        if Browser.isSame(there, url) {
            (approved, allowed, failure, arrived, coming) = (nil, url.host?.lowercased(), nil, false, isGet ? url : nil)
            return true
        }
        under = false
        guard isGet, let tidier = Browser.address(there, from: url.absoluteString), tidier.scheme == "https" else {
            refuse("That page wasn't safe to send anything to, so nothing was sent.")
            return false
        }
        start(tidier)
        return false
    }

    /// Whether a frame may load inside the page. One that may not is just left out.
    func mayFrame(_ url: URL) async -> Bool {
        guard !over else { return false }
        switch url.scheme?.lowercased() {
        case "about", "blob", "data": return true
        case "https": break
        default: return false
        }
        if let known = frames[url.absoluteString] { return known }
        guard frames.count < 200 else { return false }
        let page = at
        let said = await ask(url.absoluteString, .frame, driver)
        if said.close == true { _ = isYes(said) }
        guard !over else { return false }
        if page == at { frames[url.absoluteString] = said.ok }
        return said.ok
    }

    /// Opened from here instead, a moment from now.
    private func goSoon(_ url: URL, _ kind: Browser.Kind) {
        pending += 1
        Task {
            await go(url.absoluteString, kind)
            pending -= 1
        }
    }

    /// A page that wants a window of its own gets this one.
    private func window(_ url: URL?, isGet: Bool) {
        guard let url, !url.absoluteString.isEmpty, url.scheme != "about" else { return }
        guard isGet, Browser.isWeb(url) else { return refuse("That opens something besides a web page, so it stays closed.") }
        goSoon(url, .window)
    }

    // MARK: the assistant's hand

    /// Does one thing on the page, once, and says what came of it.
    func does(_ c: ScreenCommand) async -> Browser.Answer {
        guard !over else { return .no("closed") }
        let step = c.step ?? ""
        guard step == "open" || !blank else { return .no("closed") }
        if step == "open" { answer(false) }
        if question != nil || !["open", "look"].contains(step) && finger.isFresh { return .no("busy") }
        helping = true
        defer { helping = false }
        let end = Date().addingTimeInterval(BrowserSession.loadsIn)
        switch step {
        case "open":
            guard let url = c.url else { return .no("failed") }
            if let why = await go(url, by: .assistant) { return .no(why) }
            return await afterLoading(by: end)
        case "back", "forward":
            guard step == "back" ? web.canGoBack : web.canGoForward else { return .no("failed") }
            (note, failure, arrived) = (nil, nil, false)
            round += 1
            _ = step == "back" ? web.goBack() : web.goForward()
            await sleep(0.2)
            return await afterLoading(by: end, mustArrive: false)
        case "look":
            await settled(by: Date().addingTimeInterval(BrowserSession.looksIn))
            return await read(BrowserDriverScript.look)
        case "scroll": return await read(BrowserDriverScript.scroll, ["way": c.way ?? "down"])
        case "point":
            guard let got = await run(BrowserDriverScript.point, ["was": c.mark ?? "", "n": c.n ?? 0]) else { return .no(over ? "closed" : "failed") }
            return (got["why"] as? String).map(Browser.Answer.no) ?? Browser.Answer()
        case "press": return await acts(BrowserDriverScript.press, ["was": c.mark ?? "", "n": c.n ?? 0], by: end)
        case "type": return await acts(BrowserDriverScript.type, ["was": c.mark ?? "", "n": c.n ?? 0, "text": c.text ?? ""], by: end)
        default: return .no("failed")
        }
    }

    private func afterLoading(by end: Date, mustArrive: Bool = true) async -> Browser.Answer {
        await settled(by: end)
        if over { return .no("closed") }
        if let failure { return .no(failure) }
        guard arrived || !mustArrive else { return .no("failed") }
        let got = await read(BrowserDriverScript.look)
        return got.page == nil && got.why == nil ? .no("failed") : got
    }

    /// Once it has been pressed or sent, it has: whatever comes after, the answer is yes.
    /// With no word from the page nobody knows, and that's the answer.
    private func acts(_ script: String, _ with: [String: Any], by end: Date) async -> Browser.Answer {
        failure = nil
        guard let got = await run(script, with) else { return .no("no_answer") }
        if let why = got["why"] as? String { return .no(why) }
        await sleep(0.3)
        await settled(by: end)
        return over ? Browser.Answer() : Browser.Answer(page: await read(BrowserDriverScript.look).page)
    }

    private func read(_ script: String, _ with: [String: Any] = [:]) async -> Browser.Answer {
        guard let got = await run(script, with) else { return .no(over ? "closed" : "failed") }
        if let why = got["why"] as? String { return .no(why) }
        guard let page = got["page"] as? [String: Any] else { return .no("failed") }
        return Browser.Answer(page: page)
    }

    static let world = WKContentWorld.world(name: "assistant")

    /// What a script gave back. Nil if it broke off, or the page wouldn't let it finish.
    private func run(_ script: String, _ with: [String: Any]) async -> [String: Any]? {
        var with = with
        with["mark"] = UUID().uuidString
        let text: String? = await withCheckedContinuation { waits in
            var waits: CheckedContinuation<String?, Never>? = waits
            func done(_ s: String?) { waits?.resume(returning: s); waits = nil }
            web.callAsyncJavaScript(script, arguments: with, in: nil, in: BrowserSession.world) { got in done((try? got.get()) as? String) }
            Task { await sleep(6); done(nil) }
        }
        return text.flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] }
    }

    /// Until the page is there, or it has taken too long and is read as it is.
    private func settled(by end: Date) async {
        while !over, pending > 0 || web.isLoading, Date() < end { await sleep(0.1) }
        await sleep(0.4)                      // many pages draw themselves only then
    }

    private func sleep(_ s: Double) async { try? await Task.sleep(nanoseconds: UInt64(s * 1e9)) }
}

// MARK: - what WebKit asks

extension BrowserSession: WKNavigationDelegate, WKUIDelegate {
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = action.request.url else { return .cancel }
        let isGet = (action.request.httpMethod ?? "GET").uppercased() == "GET"
        guard let frame = action.targetFrame else {
            window(url, isGet: isGet)
            return .cancel
        }
        guard frame.isMainFrame else { return await mayFrame(url) ? .allow : .cancel }
        if action.shouldPerformDownload {
            refuse(BrowserSession.noFiles)
            return .cancel
        }
        let tapped = action.navigationType == .linkActivated
        return await mayGo(url, isGet: isGet, tapped: tapped, isStep: tapped || action.navigationType != .other) ? .allow : .cancel
    }

    static let noFiles = "That's a file, and files aren't downloaded here."

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse) async -> WKNavigationResponsePolicy {
        guard response.isForMainFrame else { return response.canShowMIMEType ? .allow : .cancel }
        guard response.response.url?.host?.lowercased() == allowed else {
            refuse("That page sent this one somewhere that wasn't checked.")
            under = false
            return .cancel
        }
        let kept = (response.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition")?.lowercased().hasPrefix("attachment") == true
        guard response.canShowMIMEType, !kept else {
            refuse(BrowserSession.noFiles)
            under = false
            return .cancel
        }
        return .allow
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        (under, arrived, hops, frames, blank, missed, boxes) = (false, true, 0, [:], false, nil, 0)
        isAt(webView.url)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { isAt(webView.url) }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { failed(error) }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { failed(error) }

    private func failed(_ error: Error) {
        let e = error as NSError
        // One we stopped, or that another took the place of.
        guard e.code != NSURLErrorCancelled, !(e.domain == "WebKitErrorDomain" && e.code == 102) else { return }
        (under, missed) = (false, coming)
        failure = failure ?? "failed"
        note = "That page didn't load."
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        (under, failure, note) = (false, "failed", "That page stopped working. Load it again.")
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        window(action.request.url, isGet: (action.request.httpMethod ?? "GET").uppercased() == "GET")
        return nil
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        asks(message, isAsked: false) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        asks(message, isAsked: true, completionHandler)
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (String?) -> Void) {
        note = "That page wanted something typed in a box of its own, and those don't open here."
        completionHandler(nil)
    }

    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) { decisionHandler(.deny) }

    func webView(_ webView: WKWebView, requestDeviceOrientationAndMotionPermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) { decisionHandler(.deny) }
}

/// Knows when a finger was last on the page, and gets in the way of nothing.
private final class FingerWatch: UIGestureRecognizer, UIGestureRecognizerDelegate {
    private var last = Date.distantPast
    var isFresh: Bool { abs(last.timeIntervalSinceNow) < BrowserSession.theirs }

    init() {
        super.init(target: nil, action: nil)
        (delegate, cancelsTouchesInView, delaysTouchesEnded) = (self, false, false)
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) { last = Date() }
    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent) { last = Date() }
    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) { last = Date(); state = .failed }
    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) { state = .failed }

    func gestureRecognizer(_ g: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }
}
