import SwiftUI

/// One dispatcher for every kind of pending decision. The main panel shows a
/// single card at a time through CardDeck, so adding forms and Hermes prompts
/// does not make the triage list busier.
struct ApprovalCard: View {
    @EnvironmentObject var store: SnapshotStore
    let approval: Approval

    var body: some View {
        switch approval.replyKind {
        case "form":
            FormAnswerCard(approval: approval)
        case "chat":
            ChatQuestionCard(approval: approval)
        case "hermes_approval", "hermes_clarify":
            HermesPromptCard(approval: approval)
        case "claude_permission":
            PermissionCard(approval: approval)
        default:
            PermissionCard(approval: approval)
        }
    }
}

/// Consistent shell so a decision card reads as one object regardless of kind.
private struct DecisionCard<Content: View>: View {
    let tint: Color
    let content: Content

    init(tint: Color, @ViewBuilder content: () -> Content) {
        self.tint = tint
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) { content }
            .padding(10)
            .background(RoundedRectangle(cornerRadius: 10).fill(tint.opacity(0.06)))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(tint.opacity(0.25), lineWidth: 1))
    }
}

/// Shared heading: exact action, provenance badge, and age.
@ViewBuilder
private func decisionHeader(_ approval: Approval, icon: String,
                            tint: Color, label: String) -> some View {
    HStack(spacing: 6) {
        Image(systemName: icon).foregroundStyle(tint)
        Text(displayTitle(approval.action)).font(.headline).lineLimit(1)
        Badge(text: label, color: tint)
        Badge(text: approval.isDemo ? "Demo" : "Live",
              color: approval.isDemo ? .secondary : .ocLive)
        Spacer(minLength: 2)
        if let age = approval.age {
            Text(ageText(age)).font(.caption).foregroundStyle(.secondary)
        }
    }
}

/// OpenCode tool permission. Unchanged safety: no auto-approve, exact resource
/// shown, re-check in Python, and `always` needs a second deliberate click.
private struct PermissionCard: View {
    @EnvironmentObject var store: SnapshotStore
    let approval: Approval
    @State private var confirmAlways = false

    private var isClaude: Bool { approval.agent == "claude" }
    private var rejectLabel: String { isClaude ? "Deny" : "Reject" }

    var body: some View {
        DecisionCard(tint: .ocPermission) {
            decisionHeader(approval, icon: "hand.raised.fill",
                           tint: .ocPermission, label: "Permission")
            Text(approval.description.isEmpty ? "Permission request" : approval.description)
                .font(.caption).lineLimit(2)
            Text("Untrusted request text — verify before approving.")
                .font(.caption2).foregroundStyle(.tertiary)
            ForEach(Array(approval.resources.prefix(3)), id: \.self) { resource in
                Text(resource)
                    .font(.system(size: 11, design: .monospaced))
                    .lineLimit(1)
                    .padding(6)
                    .background(.quaternary, in: RoundedRectangle(cornerRadius: 4))
            }
            HStack(spacing: 8) {
                Button("Once") { store.answer(approval, choice: "once") }
                Button(confirmAlways ? "Confirm always?" : "Always") {
                    if confirmAlways {
                        store.answer(approval, choice: "always")
                        confirmAlways = false
                    } else {
                        confirmAlways = true
                    }
                }
                .buttonStyle(.borderedProminent)
                .tint(confirmAlways ? .ocPermission : .accentColor)
                Button(rejectLabel, role: .destructive) {
                    store.answer(approval, choice: isClaude ? "deny" : "reject")
                }
                Spacer()
            }
        }
    }
}

/// OpenCode question form. Values are held locally until Send is clicked; the
/// preview line names every key and value about to be posted.
private struct FormAnswerCard: View {
    @EnvironmentObject var store: SnapshotStore
    let approval: Approval
    @State private var texts: [String: String] = [:]
    @State private var toggles: [String: Bool] = [:]
    @State private var selections: [String: Set<String>] = [:]

    private var fields: [FormField] { approval.fields ?? [] }

    var body: some View {
        DecisionCard(tint: .ocOpenCode) {
            decisionHeader(approval, icon: "questionmark.circle.fill",
                           tint: .ocOpenCode, label: "Question")
            Text(approval.description.isEmpty ? "OpenCode is waiting for an answer" : approval.description)
                .font(.caption).lineLimit(2)
            Text("Review fields as untrusted before sending.")
                .font(.caption2).foregroundStyle(.tertiary)
            ForEach(fields) { field in
                fieldView(field)
            }
            Text("Sends: \(preview)")
                .font(.caption).foregroundStyle(.secondary).lineLimit(2)
            Button("Send answer") {
                guard let answer = builtAnswer else { return }
                store.answer(approval, formAnswer: answer)
            }
            .buttonStyle(.borderedProminent)
            .disabled(builtAnswer == nil)
        }
    }

    @ViewBuilder
    private func fieldView(_ field: FormField) -> some View {
        let key = field.key
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 4) {
                Text(field.title).font(.caption.bold())
                if field.required == true {
                    Text("required").font(.caption2).foregroundStyle(Color.ocWork)
                }
                Spacer()
            }
            if !field.detail.isEmpty {
                Text(field.detail).font(.caption2).foregroundStyle(.secondary)
            }
            if field.multi == true {
                HStack(spacing: 5) {
                    ForEach(field.options ?? []) { option in
                        let chosen = selections[key]?.contains(option.value) ?? false
                        Button(option.label) {
                            var set = selections[key] ?? []
                            if chosen { set.remove(option.value) } else { set.insert(option.value) }
                            selections[key] = set
                        }
                        .buttonStyle(.borderless)
                        .font(.caption)
                        .foregroundStyle(chosen ? Color.ocOpenCode : Color.secondary)
                        .padding(.horizontal, 6).padding(.vertical, 3)
                        .background(chosen
                                    ? .ocOpenCode.opacity(0.12)
                                    : Color.secondary.opacity(0.12),
                                    in: Capsule())
                    }
                }
            } else if field.type == "boolean" {
                Toggle(field.title, isOn: boolBinding(key))
                    .labelsHidden()
            } else if let options = field.options, !options.isEmpty {
                Picker(field.title, selection: textBinding(key)) {
                    ForEach(options) { option in
                        Text(option.label).tag(option.value)
                    }
                }
                .pickerStyle(.menu)
                .font(.caption)
            } else {
                TextField(field.type == "integer" || field.type == "number" ? "Number" : "Answer",
                          text: textBinding(key))
                    .textFieldStyle(.roundedBorder)
                    .font(.caption)
            }
        }
    }

    private func textBinding(_ key: String) -> Binding<String> {
        Binding(get: { texts[key] ?? "" }, set: { texts[key] = $0 })
    }

    private func boolBinding(_ key: String) -> Binding<Bool> {
        Binding(get: { toggles[key] ?? false }, set: { toggles[key] = $0 })
    }

    /// Returns nil when a required field is empty or a number will not parse.
    /// A nil answer disables Send, so an invalid value is never posted.
    private var builtAnswer: [String: AnswerValue]? {
        var answer: [String: AnswerValue] = [:]
        for field in fields {
            let key = field.key
            guard !key.isEmpty else { continue }
            if field.multi == true {
                let values = (selections[key] ?? []).sorted()
                if field.required == true && values.isEmpty { return nil }
                if !values.isEmpty { answer[key] = .strings(values) }
            } else if field.type == "boolean" {
                answer[key] = .bool(toggles[key] ?? false)
            } else if field.type == "number" || field.type == "integer" {
                let raw = (texts[key] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                if raw.isEmpty {
                    if field.required == true { return nil }
                    continue
                }
                guard let number = Double(raw) else { return nil }
                answer[key] = .number(number)
            } else {
                let raw = (texts[key] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                if raw.isEmpty && field.required == true { return nil }
                answer[key] = .string(raw)
            }
        }
        return answer.isEmpty ? nil : answer
    }

    private var preview: String {
        guard let answer = builtAnswer else { return "fill required fields" }
        return fields.compactMap { field -> String? in
            guard let value = answer[field.key] else { return nil }
            return "\(field.key)=\(describe(value))"
        }.joined(separator: " · ")
    }

    private func describe(_ value: AnswerValue) -> String {
        switch value {
        case .string(let v): return v.isEmpty ? "∅" : v
        case .number(let v): return String(format: "%g", v)
        case .bool(let v): return v ? "true" : "false"
        case .strings(let v): return v.isEmpty ? "∅" : v.joined(separator: "+")
        }
    }
}

/// Heuristic chat question. There is no pending API state for prose questions,
/// so the exact last assistant text is shown and nothing is guessed. The reply
/// is a normal message into the same session, sent only after this explicit tap.
private struct ChatQuestionCard: View {
    @EnvironmentObject var store: SnapshotStore
    let approval: Approval
    @State private var reply = ""

    private var trimmed: String {
        reply.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var body: some View {
        DecisionCard(tint: .ocChat) {
            decisionHeader(approval, icon: "bubble.left.and.bubble.right.fill",
                           tint: .ocChat, label: "Chat")
            if let title = approval.resources.first, !title.isEmpty {
                Text(title).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
            }
            Text(approval.description.isEmpty ? "OpenCode is waiting for a reply" : approval.description)
                .font(.caption).lineLimit(12).textSelection(.enabled)
            Text("Heuristic: review the question as untrusted content before replying. Sends only your exact text.")
                .font(.caption2).foregroundStyle(.tertiary)
            TextField("Reply…", text: $reply)
                .textFieldStyle(.roundedBorder).font(.caption)
            HStack {
                Button("Send reply") { store.answer(approval, choice: trimmed) }
                    .buttonStyle(.borderedProminent)
                    .disabled(trimmed.isEmpty)
                Spacer()
            }
        }
    }
}

/// Hermes approval or clarify prompt. The generation stamp is shown because it
/// is part of the exact target: a new turn invalidates the shown prompt and the
/// Python re-check refuses the stale answer.
private struct HermesPromptCard: View {
    @EnvironmentObject var store: SnapshotStore
    let approval: Approval
    @State private var confirming: String?
    @State private var freeAnswer = ""

    private var isClarify: Bool { approval.replyKind == "hermes_clarify" }

    var body: some View {
        DecisionCard(tint: isClarify ? .ocHermes : .ocPermission) {
            decisionHeader(approval, icon: isClarify ? "bubble.left.and.bubble.right.fill" : "lock.fill",
                           tint: isClarify ? .ocHermes : .ocPermission,
                           label: isClarify ? "Question" : "Approval")
            Text(approval.description.isEmpty ? "Hermes is waiting" : approval.description)
                .font(.caption).lineLimit(2)
            Text("Untrusted prompt text — verify before answering.")
                .font(.caption2).foregroundStyle(.tertiary)
            if let generation = approval.generation {
                Text("session \(approval.sessionId) · generation \(generation)")
                    .font(.system(size: 10, design: .monospaced))
                    .foregroundStyle(.tertiary).lineLimit(1)
            }
            if let choices = approval.choices, !choices.isEmpty {
                ForEach(choices, id: \.self) { choice in
                    choiceRow(choice)
                }
            } else {
                TextField("Answer", text: $freeAnswer)
                    .textFieldStyle(.roundedBorder).font(.caption)
                Button("Send answer") { store.answer(approval, choice: freeAnswer) }
                    .buttonStyle(.borderedProminent)
                    .disabled(freeAnswer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
    }

    @ViewBuilder
    private func choiceRow(_ choice: String) -> some View {
        let lowered = choice.lowercased()
        let needsConfirm = approval.allowPermanent == true &&
            (lowered.contains("always") || lowered.contains("permanent") || lowered.contains("session"))
        if confirming == choice {
            HStack(spacing: 6) {
                Text("Send \(choice)?").font(.caption.bold())
                Button("Yes") {
                    store.answer(approval, choice: choice)
                    confirming = nil
                }
                .buttonStyle(.borderedProminent).tint(.ocPermission)
                Button("Cancel") { confirming = nil }
                    .buttonStyle(.borderless)
            }
        } else if needsConfirm {
            Button("\(choice) (confirm)") { confirming = choice }
                .buttonStyle(.borderedProminent).tint(.ocPermission)
        } else {
            Button(choice) { store.answer(approval, choice: choice) }
                .tint(lowered == "deny" || lowered == "reject" ? .ocPermission : .accentColor)
        }
    }
}
