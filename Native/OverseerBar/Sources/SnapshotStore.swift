import Foundation
import AppKit

@MainActor
final class SnapshotStore: ObservableObject {
    @Published var snapshot: Snapshot?
    @Published var error: String?
    @Published var isRefreshing = false
    @Published var history: [String: [Double]] = [:]
    @Published var lastReply: String?
    // Shown in the footer so a failed focus is never silent.
    @Published var focusStatus: String?
    // Local-only acknowledgements. They never change an agent's state.
    @Published var acknowledgedSessions: Set<String> = []

    private let python = "/usr/bin/python3"
    private var project: String {
        // 1. Explicit override via env (for dev/test)
        if let override = ProcessInfo.processInfo.environment["OVERSEER_PROJECT_ROOT"],
           !override.isEmpty { return override }
        // 2. Bundled resource (for distributed app) — overseer_core copied into Resources/
        if let resourcesURL = Bundle.main.resourceURL {
            let coreURL = resourcesURL.appendingPathComponent("overseer_core", isDirectory: true)
            if FileManager.default.fileExists(atPath: coreURL.path) {
                return coreURL.deletingLastPathComponent().path
            }
        }
        // 3. Dev fallback (current behavior)
        return NSHomeDirectory() + "/Projects/overseer-menubar"
    }
    private var timer: Timer?

    /// Defaults-on preferences need an explicit fallback: `bool(forKey:)` alone
    /// reports false for a key that was never written.
    private static func preference(_ key: String, fallback: Bool) -> Bool {
        UserDefaults.standard.object(forKey: key) as? Bool ?? fallback
    }

    init() {
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
    }

    func refresh() {
        guard !isRefreshing else { return }
        isRefreshing = true
        let project = self.project
        let python = self.python
        let chatQuestions = Self.preference("chatQuestions", fallback: true)

        Task.detached(priority: .utility) {
            let task = Process()
            task.executableURL = URL(fileURLWithPath: python)
            var args = ["-m", "overseer_core.cli", "--json", "--approvals"]
            if !chatQuestions { args.append("--no-chat-questions") }
            task.arguments = args
            task.currentDirectoryURL = URL(fileURLWithPath: project)
            task.environment = [
                "PYTHONPATH": project,
                "HOME": NSHomeDirectory(),
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            ]
            let pipe = Pipe()
            let errPipe = Pipe()
            task.standardOutput = pipe
            task.standardError = errPipe
            let data: Data
            do {
                try task.run()
            } catch {
                await MainActor.run { self.isRefreshing = false; self.error = error.localizedDescription }
                return
            }
            // Hard timeout to avoid wedging the UI if Python hangs.
            let deadline = Date().addingTimeInterval(12)
            while task.isRunning, Date() < deadline {
                usleep(50_000)
            }
            if task.isRunning {
                task.terminate()
                usleep(200_000)
                if task.isRunning {
                    kill(task.processIdentifier, SIGKILL)
                }
                await MainActor.run {
                    self.isRefreshing = false
                    self.error = "Collector timed out after 12s"
                }
                return
            }
            data = pipe.fileHandleForReading.readDataToEndOfFile()
            guard task.terminationStatus == 0 else {
                let errText = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                let outText = String(data: data, encoding: .utf8) ?? ""
                let msg = (errText.isEmpty ? outText : errText).trimmingCharacters(in: .whitespacesAndNewlines)
                await MainActor.run {
                    self.isRefreshing = false
                    self.error = msg.isEmpty ? "Collector failed (exit \(task.terminationStatus))" : msg
                }
                return
            }
            do {
                let decoded = try JSONDecoder().decode(Snapshot.self, from: data)
                // Optional UI-only fixtures. Settings → Demo cards. Nothing
                // here reaches the reply CLI, OpenCode, or the audit log.
                let snap = Self.withDemoCards(decoded)
                await MainActor.run {
                    self.snapshot = snap
                    self.error = decoded.approval_error
                    self.isRefreshing = false
                    self.record(snap.rows)
                    // Local presentation only. Never answers or audits a card.
                    CardNotifier.shared.observe(Self.cardNotices(snap))
                }
            } catch {
                await MainActor.run {
                    self.isRefreshing = false
                    self.error = "bad snapshot: \(error.localizedDescription)"
                }
            }
        }
    }

    /// Injects clearly labelled UI fixtures when Settings → Demo cards is on.
    /// Every request kind is represented so the cards can be exercised without
    /// touching a harness. All ids use a `demo-` prefix that `answer()` refuses
    /// to send to the real reply CLI.
    nonisolated private static func withDemoCards(_ snap: Snapshot) -> Snapshot {
        guard UserDefaults.standard.bool(forKey: "demoCards") else { return snap }
        let now = Date().timeIntervalSince1970

        let approvals = [
            Approval(requestId: "demo-write-1", sessionId: "demo-session-1",
                     agent: "opencode", action: "write", kind: "permission",
                     resources: ["~/demo.md  (content: hello, world)"],
                     description: "DEMO — create ~/demo.md containing “hello, world”. No file is written.",
                     choices: ["once", "always", "reject"], generation: nil,
                     allowPermanent: nil, fields: nil, created: now, age: 4),
            Approval(requestId: "demo-shell-2", sessionId: "demo-session-2",
                     agent: "opencode", action: "shell", kind: "permission",
                     resources: ["rm -rf ./DerivedData  (local build cache)"],
                     description: "DEMO — delete a local build cache. Nothing is deleted.",
                     choices: ["once", "always", "reject"], generation: nil,
                     allowPermanent: nil, fields: nil, created: now - 10, age: 14),
            Approval(requestId: "demo-browser-3", sessionId: "demo-session-3",
                     agent: "opencode", action: "browser", kind: "permission",
                     resources: ["https://example.com/demo  (read-only fetch)"],
                     description: "DEMO — open a page. No network request is made.",
                     choices: ["once", "always", "reject"], generation: nil,
                     allowPermanent: nil, fields: nil, created: now - 22, age: 26),
            Approval(requestId: "demo-form-4", sessionId: "demo-session-4",
                     agent: "opencode", action: "Pick a port", kind: "form",
                     resources: [],
                     description: "DEMO — answer a question form. Nothing is sent.",
                     choices: nil, generation: nil, allowPermanent: nil,
                     fields: [
                        FormField(key: "port", title: "Port", detail: "Pick one",
                                  type: "string",
                                  options: [FormOption(value: "49374", label: "49374"),
                                            FormOption(value: "8080", label: "8080")],
                                  multi: false, required: true),
                        FormField(key: "note", title: "Note", detail: "Optional free text",
                                  type: "string", options: [], multi: false, required: false),
                     ],
                     created: now - 5, age: 5),
            Approval(requestId: "demo-hermes-5", sessionId: "demo-session-5",
                     agent: "hermes", action: "rm -rf ./DerivedData", kind: "hermes_approval",
                     resources: ["rm -rf ./DerivedData  (local build cache)"],
                     description: "DEMO — Hermes asks for approval. Nothing is approved.",
                     choices: ["once", "session", "always", "deny"], generation: 7,
                     allowPermanent: true, fields: nil, created: now - 8, age: 8),
            Approval(requestId: "demo-chat-6", sessionId: "demo-session-6",
                     agent: "opencode", action: "Chat question", kind: "chat",
                     resources: ["Demo session"],
                     description: "DEMO — Should I keep the leading activity dial or move it back to the trailing edge?",
                     choices: nil, generation: nil, allowPermanent: nil,
                     fields: nil, created: now - 3, age: 3),
            Approval(requestId: "demo-claude-7", sessionId: "demo-session-7",
                     agent: "claude", action: "bash", kind: "claude_permission",
                     resources: ["bash echo hello"],
                     description: "DEMO — Claude wants to run echo. Nothing is executed.",
                     choices: ["once", "always", "deny"], generation: nil,
                     allowPermanent: false, fields: nil, created: now - 1, age: 1),
        ] // demo fixtures come last so a real request is never buried behind them
        let allApprovals = (snap.approvals ?? []) + approvals

        let child = Subagent(key: "demo:child-1", session_id: "demo-child-1",
                             title: "demo-subagent-api-cleanup",
                             agent_kind: "build", state: "busy",
                             last_activity: now, age: 2,
                             active_tool: "shell: swiftlint --fix", focus: nil)

        let busy = AgentRow(
            key: "demo:busy-1", agent: "opencode",
            title: "demo-write-hello-world", summary: "Running write: ~/demo.md ← hello, world", state: "busy", level: "busy",
            last_activity: now, age: 0, context_tokens: 48213,
            cwd: "~/Projects/overseer-menubar", branch: "feature/deck-ui",
            wait_since: nil, error: nil, error_at: nil, focus: nil,
            source: "demo", harness: "Demo", agent_kind: "build",
            active_tools: [
                ActiveTool(name: "write", detail: "~/demo.md ← hello, world", dangerous: true),
                ActiveTool(name: "shell", detail: "swift build -c release", dangerous: true),
            ],
            approved_actions: ["write:~/demo.md", "shell:swift build"],
            subagents: [child],
            extra: RowExtra(session_id: "demo-session-1", role: "demo-parent",
                            heuristic: true, running_tool: "write",
                            last_type: "tool_use", subagent_count: 1))

        let waiting = AgentRow(
            key: "demo:waiting-1", agent: "hermes",
            title: "demo-shell-derived-data", summary: "Running shell: rm -rf ./DerivedData", state: "waiting", level: "wait",
            last_activity: now - 25, age: 25, context_tokens: 12840,
            cwd: "~/Projects/overseer-menubar", branch: "main",
            wait_since: now - 25, error: "DEMO: simulated tool timeout",
            error_at: now - 20, focus: nil,
            source: "demo", harness: "Demo", agent_kind: "build",
            active_tools: [
                ActiveTool(name: "shell", detail: "rm -rf ./DerivedData", dangerous: true),
            ],
            approved_actions: ["shell:rm -rf ./DerivedData"],
            subagents: [],
            extra: RowExtra(session_id: "demo-session-2", role: "demo-waiter",
                            heuristic: true, running_tool: "shell",
                            last_type: "permission_request", subagent_count: 0))

        return Snapshot(collected_at: snap.collected_at,
                        thresholds: snap.thresholds,
                        counts: snap.counts,
                        warnings: snap.warnings + ["DEMO cards active — turn them off in Settings"],
                        rows: [busy, waiting] + snap.rows,
                        approvals: allApprovals,
                        approval_error: snap.approval_error)
    }

    /// Cards that can produce a quiet notification: pending decisions and the
    /// labelled dangerous-work heuristic. IDs are stable across polls, which
    /// is what makes de-duplication possible without touching harness state.
    nonisolated private static func cardNotices(_ snap: Snapshot) -> [CardNotice] {
        var notices: [CardNotice] = []
        for approval in snap.approvals ?? [] {
            notices.append(CardNotice(
                id: "approval:\(approval.requestId)",
                kind: approval.isDemo ? .demoApproval : .approval,
                title: approval.replyKind == "chat" ? "OpenCode question" : "\(approval.agent) approval",
                detail: approval.replyKind == "chat"
                    ? approval.description
                    : (approval.resources.first ?? approval.description)))
        }
        for row in snap.rows {
            for tool in row.active_tools ?? [] where tool.dangerous {
                notices.append(CardNotice(
                    id: "work:\(row.key):\(tool.name)",
                    kind: .work,
                    title: row.title,
                    detail: tool.detail.isEmpty ? tool.name : tool.detail))
            }
        }
        return notices
    }

    private func record(_ rows: [AgentRow]) {
        var next = history
        for row in rows {
            let heat: Double
            switch row.state {
            case "busy": heat = 1.0
            case "waiting": heat = 0.75
            default:
                let age = Double(row.age ?? 0)
                heat = max(0.05, 0.45 - age / 600.0)
            }
            var series = next[row.key] ?? []
            series.append(heat)
            if series.count > 40 { series.removeFirst(series.count - 40) }
            next[row.key] = series
        }
        history = next
    }

    // MARK: - Local audit

    /// Appends one line to the same 0600 log the Python action path writes.
    /// Local-only actions are marked as such; they never masquerade as replies.
    private func auditLocal(_ kind: String, session: String, detail: String) {
        let record: [String: Any] = [
            "ok": true,
            "kind": kind,
            "source": "menu-bar",
            "session_id": session,
            "detail": detail,
            "at": Date().timeIntervalSince1970,
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: record,
                                                     options: [.sortedKeys]),
              var line = String(data: data, encoding: .utf8) else { return }
        line += "\n"
        let dir = NSHomeDirectory() + "/.local/state/overseer-menubar"
        let path = dir + "/approvals.jsonl"
        let manager = FileManager.default
        try? manager.createDirectory(atPath: dir, withIntermediateDirectories: true)
        if !manager.fileExists(atPath: path) {
            manager.createFile(atPath: path, contents: nil,
                               attributes: [.posixPermissions: NSNumber(value: 0o600)])
        }
        try? manager.setAttributes([.posixPermissions: NSNumber(value: 0o600)],
                                   ofItemAtPath: path)
        guard let handle = try? FileHandle(forWritingTo: URL(fileURLWithPath: path)) else { return }
        defer { try? handle.close() }
        _ = try? handle.seekToEnd()
        try? handle.write(contentsOf: Data(line.utf8))
    }

    // MARK: - Session actions

    func focus(_ row: AgentRow) {
        applyFocus(row.focus, label: displayTitle(row.title),
                   session: row.extra?.session_id ?? row.key,
                   appOnly: row.harness == "OpenCode")
    }

    /// Child sessions carry their own focus target (currently the parent app,
    /// since OpenCode Desktop has no session-level deep link). Kept separate
    /// from focus(_:) so neither path can accidentally answer a permission.
    func focus(_ subagent: Subagent) {
        applyFocus(subagent.focus, label: displayTitle(subagent.title),
                   session: subagent.session_id, appOnly: true)
    }

    /// Single focus path for rows and children. Always reports an outcome in
    /// the footer: silent no-ops were the reason a click could look broken.
    private func applyFocus(_ target: Focus?, label: String, session: String, appOnly: Bool) {
        guard let target else {
            focusStatus = "No focus target for \(label)"
            return
        }
        auditLocal("focus", session: session,
                   detail: "\(label) → \(target.kind):\(target.value)")
        switch target.kind {
        case "url":
            guard let url = URL(string: target.value),
                  let scheme = url.scheme?.lowercased(),
                  ["http", "https", "hermes"].contains(scheme) else {
                auditLocal("focus-blocked", session: session,
                           detail: "Blocked unsafe or invalid URL for \(label)")
                focusStatus = "Blocked unsafe link for \(label)"
                return
            }
            let ok = NSWorkspace.shared.open(url)
            focusStatus = ok ? "Opened \(label)" : "Could not open \(label)"
        case "app":
            guard let bundle = target.bundle_id,
                  let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundle) else {
                focusStatus = "App not found for \(label)"
                return
            }
            let config = NSWorkspace.OpenConfiguration()
            config.activates = true
            NSWorkspace.shared.openApplication(at: url, configuration: config) { _, error in
                Task { @MainActor in
                    if let error {
                        self.focusStatus = "Focus failed: \(error.localizedDescription)"
                    } else {
                        // Honest about Desktop 2.3.2: app activation only, no
                        // session-level URL scheme exists yet.
                        if appOnly {
                            let id = session
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(id, forType: .string)
                            self.focusStatus = "Activated OpenCode (no session deep-link). Session ID copied: \(id)"
                        } else {
                            self.focusStatus = "Activated \(bundle)"
                        }
                    }
                }
            }
        default:
            focusStatus = "Unknown focus type for \(label)"
        }
    }

    func focusFirstWaiting() {
        guard let rows = snapshot?.rows else { return }
        if let row = rows.first(where: { $0.state == "waiting" }) { focus(row) }
        else if let first = rows.first { focus(first) }
    }

    /// Copy the real session id, not the grouping key. Audited locally so the
    /// clipboard action is as explicit as a reply.
    func copySessionID(_ row: AgentRow) {
        let id = row.extra?.session_id ?? row.key
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(id, forType: .string)
        auditLocal("copy-session-id", session: id,
                   detail: "Copied session ID for \(displayTitle(row.title))")
        focusStatus = "Copied session ID \(id)"
    }

    /// Local acknowledgement only. It changes no agent state and sends nothing.
    func acknowledge(_ row: AgentRow) {
        let id = row.extra?.session_id ?? row.key
        acknowledgedSessions.insert(id)
        auditLocal("local-ack", session: id,
                   detail: "Acknowledged \(displayTitle(row.title)) locally; no agent state changed")
        focusStatus = "Acknowledged locally — no agent state changed"
    }

    // MARK: - Replies

    /// Explicit, user-initiated answer only. Fail closed; refresh afterwards.
    /// The Python side re-checks pending state before every real mutation.
    func answer(_ approval: Approval, choice: String = "",
                formAnswer: [String: AnswerValue]? = nil) {
        // Demo cards are UI-only. Never let one reach the real reply CLI.
        if approval.isDemo {
            lastReply = "DEMO answered \(choice.isEmpty ? "form" : choice) — no real request touched"
            return
        }
        let session = approval.sessionId
        let request = approval.requestId
        let kind = approval.replyKind
        let project = self.project
        let python = self.python

        var extra: [String] = ["--reply-kind", kind]
        switch kind {
        case "permission":
            guard ["once", "always", "reject"].contains(choice) else {
                lastReply = "Invalid permission choice"
                return
            }
            extra += ["--reply-choice", choice]
        case "claude_permission":
            guard ["once", "always", "deny"].contains(choice) else {
                lastReply = "Invalid permission choice"
                return
            }
            extra += ["--reply-choice", choice]
        case "form":
            guard let formAnswer, !formAnswer.isEmpty else {
                lastReply = "Form has no answers to send"
                return
            }
            guard let json = Self.encodeAnswer(formAnswer) else {
                lastReply = "Could not encode form answer"
                return
            }
            extra += ["--reply-answer", json]
        case "chat":
            let text = choice.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty, text.count <= 2000 else {
                lastReply = "Empty or overly long chat reply"
                return
            }
            extra += ["--reply-choice", text]
        case "hermes_approval", "hermes_clarify":
            guard !choice.isEmpty, let generation = approval.generation else {
                lastReply = "Prompt is missing its generation — try refreshing"
                return
            }
            extra += ["--reply-choice", choice, "--reply-generation", String(generation)]
        default:
            lastReply = "Unknown request kind \(kind)"
            return
        }

        Task.detached(priority: .userInitiated) {
            let task = Process()
            task.executableURL = URL(fileURLWithPath: python)
            task.arguments = ["-m", "overseer_core.cli",
                              "--reply-session", session,
                              "--reply-id", request] + extra
            task.currentDirectoryURL = URL(fileURLWithPath: project)
            task.environment = [
                "PYTHONPATH": project,
                "HOME": NSHomeDirectory(),
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            ]
            let pipe = Pipe()
            let errPipe = Pipe()
            task.standardOutput = pipe
            task.standardError = errPipe
            do {
                try task.run()
            } catch {
                await MainActor.run { self.lastReply = "Reply failed: \(error.localizedDescription)" }
                return
            }
            let deadline = Date().addingTimeInterval(15)
            while task.isRunning, Date() < deadline {
                usleep(50_000)
            }
            if task.isRunning {
                task.terminate()
                usleep(200_000)
                if task.isRunning { kill(task.processIdentifier, SIGKILL) }
                await MainActor.run { self.lastReply = "Reply timed out — not confirmed" }
                return
            }
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            do {
                let result = try JSONDecoder().decode(ReplyResult.self, from: data)
                await MainActor.run {
                    let verb: String
                    if kind == "form" { verb = "Sent answer" }
                    else if kind == "chat" { verb = "Sent reply" }
                    else { verb = "Answered \(choice)" }
                    self.lastReply = result.ok
                        ? "\(verb) · \(displayTitle(approval.action))"
                        : (result.error.isEmpty ? "Failed" : result.error)
                    self.refresh()
                }
            } catch {
                let errText = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                let msg = errText.trimmingCharacters(in: .whitespacesAndNewlines)
                await MainActor.run { self.lastReply = msg.isEmpty ? "Reply failed: \(error.localizedDescription)" : msg }
            }
        }
    }

    nonisolated private static func encodeAnswer(_ answer: [String: AnswerValue]) -> String? {
        guard let data = try? JSONEncoder().encode(answer) else { return nil }
        return String(data: data, encoding: .utf8)
    }
}
