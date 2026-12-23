// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AppIntents

/// "Ask" and the app's name, to Siri. Also in Shortcuts and Spotlight, and for
/// the Action Button on an iPhone too old for the talk button.
///
/// Only on an unlocked phone: whoever asks is taken for the owner, so on a
/// locked one iOS asks for Face ID or the passcode first.
struct AskAssistantIntent: AppIntent {
    static let title: LocalizedStringResource = "Ask a question"
    static let description = IntentDescription("Asks the assistant on your Mac, and says the answer.")
    static let openAppWhenRun = false
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresLocalDeviceAuthentication

    @Parameter(title: "Question", requestValueDialog: "What's your question?")
    var question: String

    /// So does Siri. In a shortcut the answer is handed to the next step.
    @Parameter(title: "Ask for another after it", default: false)
    var goesOn: Bool

    init() {}

    init(goesOn: Bool) { self.goesOn = goesOn }

    static var parameterSummary: some ParameterSummary {
        Summary("Ask \(\.$question)") { \.$goesOn }
    }

    @MainActor
    func perform() async throws -> some IntentResult & ReturnsValue<String> & ProvidesDialog {
        let words = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !words.isEmpty, !SiriAsk.isNo(words) else { return .result(value: "", dialog: "Okay.") }
        switch await Parts.shared.siri.ask(words) {
        case .answer(let said) where !goesOn: return .result(value: said, dialog: "\(said)")
        case .answer(let said):
            // Siri says this, listens, and asks here again with what it hears. Saying nothing ends it.
            throw $question.needsValueError("\(said) \(SiriAsk.next)")
        case .over(let said): return .result(value: said, dialog: "\(said)")
        }
    }
}

/// What to say. Each has to have the app's name in it.
struct AssistantPhrases: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: AskAssistantIntent(goesOn: true),
                    phrases: ["Ask \(.applicationName)", "Ask \(.applicationName) a question", "Talk to \(.applicationName)"],
                    shortTitle: "Ask a question", systemImageName: "waveform")
    }
}
