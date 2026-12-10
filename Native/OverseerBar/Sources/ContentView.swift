import SwiftUI
import AppKit

func ageText(_ seconds: Int?) -> String {
    guard let s = seconds else { return "" }
    if s < 60 { return "\(s)s" }
    if s < 3600 { return "\(s / 60)m" }
    return "\(s / 3600)h"
}

func agentColor(_ agent: String) -> Color {
    switch agent {
    case "hermes": return .ocHermes
    case "opencode": return .ocOpenCode
    case "claude": return .ocClaude
    default: return .secondary
    }
}

/// Softer semantic colors — replaces harsh primary/secondary accents so the
/// panel reads as quiet native UI instead of an alarm dashboard.
extension Color {
    static let ocPermission = Color(red: 0.76, green: 0.36, blue: 0.36) // muted rose
    static let ocWork       = Color(red: 0.90, green: 0.58, blue: 0.28) // muted amber
    static let ocHermes     = Color(red: 0.60, green: 0.48, blue: 0.80) // muted lavender
    static let ocOpenCode   = Color(red: 0.40, green: 0.56, blue: 0.70) // muted steel blue
    static let ocClaude     = Color(red: 0.80, green: 0.50, blue: 0.30) // muted terracotta
    static let ocLive       = Color(red: 0.44, green: 0.64, blue: 0.44) // muted green
    static let ocDangerous  = Color(red: 0.86, green: 0.48, blue: 0.38) // soft red-orange
    static let ocChat       = Color(red: 0.38, green: 0.62, blue: 0.62) // muted teal
}

/// Turns collector slugs (`victor-desky-desk-buddy`, `buildAgent_v2`) into
/// something a human can scan in the main list. The raw string is never lost:
/// SessionDetailView shows it verbatim under "Raw title".
func displayTitle(_ raw: String) -> String {
    var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    if text.isEmpty { return "Untitled session" }

    // A dash touching whitespace is a separator the collector meant as prose.
    text = text.replacingOccurrences(of: " -", with: " — ")
    text = text.replacingOccurrences(of: "- ", with: " — ")
    // Slug punctuation becomes word breaks.
    text = text.replacingOccurrences(of: "-", with: " ")
    text = text.replacingOccurrences(of: "_", with: " ")
    text = splitCamelCase(text)

    let words = text.split(whereSeparator: { $0.isWhitespace }).map { word -> String in
        let lower = word.lowercased()
        if ["api", "cli", "ui", "db", "ai", "mcp", "tts", "http", "json", "url", "id"].contains(lower) {
            return lower.uppercased()
        }
        guard let first = word.first else { return "" }
        return String(first).uppercased() + String(word.dropFirst())
    }
    return words.isEmpty ? "Untitled session" : words.joined(separator: " ")
}

/// Splits `deskBuddy` into `desk Buddy` without breaking existing acronyms.
private func splitCamelCase(_ text: String) -> String {
    let chars = Array(text)
    var out = ""
    for (index, char) in chars.enumerated() {
        if index > 0, char.isUppercase,
           chars[index - 1].isLowercase || chars[index - 1].isNumber {
            out.append(" ")
        }
        out.append(char)
    }
    return out
}

struct PanelView: View {
    @EnvironmentObject var store: SnapshotStore
    @State private var collapsed: Set<String> = []
    // Harnesses whose full session list has been expanded past the preview.
    @State private var expandedHarnesses: Set<String> = []
    // Persisted by AppStorage. The toggle lives in the gear popover below.
    @AppStorage("showSubagents") private var showSubagents = true
    @State private var showSettings = false
    // When true the panel's list is replaced by a focused subview.
    @State private var showsActiveOnly = false
    @State private var showsApprovalsOnly = false
    // Set by the ⓘ button on a row. Takes precedence over the other subviews
    // so returning from detail lands back wherever you came from.
    @State private var selectedRow: AgentRow?
    // Deck positions live in the parent so the navigator can sit on the
    // section header line rather than taking up a row under the card.
    @State private var approvalIndex = 0
    @State private var workIndex = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider()
            if let row = selectedRow {
                SessionDetailView(row: row) { selectedRow = nil }
                    .transition(.opacity)
            } else if showsApprovalsOnly {
                ApprovalRequestsView { showsApprovalsOnly = false }
                    .transition(.opacity)
            } else if showsActiveOnly {
                ActiveSessionsView(onBack: { showsActiveOnly = false },
                                   onDetail: { selectedRow = $0 })
                    .transition(.opacity)
            } else {
                // Measured height keeps the menu bar panel from rendering empty
                // while still growing on expand and scrolling past 640 pt.
                PanelScrollView {
                    // Sections separate by whitespace, not dividers — the
                    // colored headers already mark where each one starts.
                    VStack(alignment: .leading, spacing: 0) {
                        if let error = store.error {
                            HStack(spacing: 6) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                Text(error).font(.caption).lineLimit(2)
                            }
                            .foregroundStyle(Color.ocWork)
                            .padding(.horizontal, 12).padding(.vertical, 8)
                        }
                        approvalsSection
                        workSection
                        sessionsSection
                    }
                }
                .transition(.opacity)
            }
            footer
        }
        .animation(.easeInOut(duration: 0.12), value: showsActiveOnly)
        .animation(.easeInOut(duration: 0.12), value: showsApprovalsOnly)
        .animation(.easeInOut(duration: 0.12), value: selectedRow?.key)
        // No fixed height: an empty or folded panel shrinks to its content, and
        // expanding a harness grows it. The cap lives on the ScrollView below,
        // so only long lists scroll instead of reserving dead space here.
        .frame(width: 390)
    }

    private func isCollapsed(_ key: String) -> Bool { collapsed.contains(key) }

    private func toggle(_ key: String) {
        withAnimation(.easeInOut(duration: 0.12)) {
            if collapsed.contains(key) { collapsed.remove(key) }
            else { collapsed.insert(key) }
        }
    }

    /// Sessions shown per harness before that harness's "show all" link appears.
    private let previewLimit = 3

    private func showsAll(_ harness: String) -> Bool {
        expandedHarnesses.contains(harness)
    }

    /// Per-harness expansion is independent of the collapse chevron, so you can
    /// fold a harness while it is showing all of its rows.
    private func toggleShowAll(_ harness: String) {
        withAnimation(.easeInOut(duration: 0.12)) {
            if expandedHarnesses.contains(harness) { expandedHarnesses.remove(harness) }
            else { expandedHarnesses.insert(harness) }
        }
    }

    /// Both count pills switch to the same filtered in-panel view so they
    /// can't disagree about what "active" means.
    private func showActiveOnly() {
        showsActiveOnly = true
    }

    /// The deck navigator is a sibling of the collapse button, never a child —
    /// nested Buttons don't tap reliably inside a menu bar panel.
    @ViewBuilder
    private func sectionHeader(_ title: String, key: String, icon: String,
                               color: Color, count: Int,
                               navigator: AnyView? = nil) -> some View {
        HStack(spacing: 5) {
            Button { toggle(key) } label: {
                HStack(spacing: 5) {
                    Image(systemName: isCollapsed(key) ? "chevron.right" : "chevron.down")
                        .font(.body).foregroundStyle(.secondary)
                    Image(systemName: icon).foregroundStyle(color)
                    Text(title).font(.headline).foregroundStyle(color)
                    Text("\(count)").font(.subheadline).foregroundStyle(.secondary)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            Spacer(minLength: 4)
            if let navigator = navigator { navigator }
        }
    }

    private var header: some View {
        HStack(spacing: 8) {
            Image(systemName: "binoculars").font(.title2)
            VStack(alignment: .leading, spacing: 1) {
                Text("Overseer").font(.title3.bold())
                // Quiet by default — the counts live in the sections now.
                if let subtitle = subtitle {
                    Text(subtitle)
                        .font(.body).foregroundStyle(Color.ocWork).lineLimit(1)
                }
            }
            Spacer(minLength: 2)
            HStack(spacing: 5) {
                if let approvals = store.snapshot?.approvals, !approvals.isEmpty {
                    Button { showsApprovalsOnly = true } label: {
                        Badge(text: "\(approvals.count) decision", color: .ocPermission)
                    }
                    .buttonStyle(.plain)
                }
                activePill
            }
            Button { store.refresh() } label: {
                Image(systemName: "arrow.clockwise")
            }
            .buttonStyle(.borderless)
            .disabled(store.isRefreshing)
            .help("Refresh snapshot now")
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
    }

    /// Busy and waiting used to be two pills with the same action. They now
    /// share one capsule with two coloured segments, so the header stays short.
    @ViewBuilder
    private var activePill: some View {
        if let c = store.snapshot?.counts, c.busy + c.waiting > 0 {
            Button { showActiveOnly() } label: {
                HStack(spacing: 5) {
                    if c.waiting > 0 {
                        Text("\(c.waiting) wait").foregroundStyle(Color.ocPermission)
                    }
                    if c.busy > 0 {
                        Text("\(c.busy) busy").foregroundStyle(Color.ocWork)
                    }
                }
                .font(.body.bold())
                .padding(.horizontal, 8).padding(.vertical, 4)
                .background(.quaternary.opacity(0.7), in: Capsule())
            }
            .buttonStyle(.plain)
        }
    }

    /// Only visible when the collector itself needs a look. Approval and busy
    /// counts already have pills, so repeating them here is just noise.
    private var subtitle: String? {
        if let error = store.error, !error.isEmpty { return error }
        guard let snap = store.snapshot else { return "connecting…" }
        let age = Int(Date().timeIntervalSince1970 - snap.collected_at)
        return age > 30 ? "collector behind · \(ageText(age))" : nil
    }

    private var approvalsSection: some View {
        Group {
            let approvals = store.snapshot?.approvals ?? []
            if !approvals.isEmpty {
                VStack(alignment: .leading, spacing: 9) {
                    sectionHeader("Needs your approval", key: "approvals",
                                  icon: "exclamationmark.triangle.fill",
                                  color: .ocPermission, count: approvals.count,
                                  navigator: isCollapsed("approvals") ? nil :
                                    AnyView(DeckNavigator(items: approvals,
                                                          index: $approvalIndex, color: .ocPermission)))
                    if !isCollapsed("approvals") {
                        CardDeck(items: approvals, index: $approvalIndex,
                                 emptyText: "No pending requests",
                                 showsNavigator: false) { approval in
                            ApprovalCard(approval: approval)
                        }
                    }
                }
                .padding(.horizontal, 12).padding(.vertical, 10)
            }
        }
    }

    private var workSection: some View {
        Group {
            let inFlight = (store.snapshot?.rows ?? []).filter { row in
                (row.active_tools ?? []).contains { $0.dangerous }
            }
            if !inFlight.isEmpty {
                VStack(alignment: .leading, spacing: 9) {
                    sectionHeader("Approved work in flight", key: "work",
                                  icon: "bolt.shield.fill",
                                  color: .ocWork, count: inFlight.count,
                                  navigator: isCollapsed("work") ? nil :
                                    AnyView(DeckNavigator(items: inFlight,
                                                          index: $workIndex, color: .ocWork)))
                    if !isCollapsed("work") {
                        CardDeck(items: inFlight, index: $workIndex,
                                 emptyText: "Nothing dangerous running",
                                 showsNavigator: false) { row in
                            WorkCard(row: row)
                        }
                    }
                }
                .padding(.horizontal, 12).padding(.vertical, 10)
            }
        }
    }

    private var sessionsSection: some View {
        // No section header: each harness header carries its own name and
        // count, so a second label above them only costs vertical space.
        VStack(alignment: .leading, spacing: 10) {
            ForEach(groupedSessions) { group in
                harnessView(group, onDetail: { selectedRow = $0 })
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
    }

    @ViewBuilder
    private func harnessView(_ group: HarnessGroup,
                             onDetail: @escaping (AgentRow) -> Void) -> some View {
        let key = "harness:" + group.name
        let collapsed = isCollapsed(key)
        let showAll = showsAll(group.name)
        // Expanded: the newest three, with a local link for the rest.
        // Collapsed: just the newest one, rendered small, so a folded harness
        // still says what it is doing. group.rows is already newest-first.
        let visible = showAll ? group.rows : Array(group.rows.prefix(previewLimit))
        let rows = collapsed ? Array(group.rows.prefix(1)) : visible
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                // The expand link is a sibling of the collapse Button: nested
                // Buttons don't tap reliably inside a menu bar panel.
                Button { toggle(key) } label: {
                    HStack(spacing: 6) {
                        Image(systemName: collapsed ? "chevron.right" : "chevron.down")
                            .font(.body).foregroundStyle(.secondary)
                        Image(systemName: group.name == "Hermes" ? "h.circle.fill" : (group.name == "OpenCode" ? "o.circle.fill" : "c.circle.fill"))
                            .foregroundStyle(group.name == "Hermes" ? Color.ocHermes : (group.name == "OpenCode" ? Color.ocOpenCode : Color.ocClaude))
                        // Headline weight gives hierarchy without shouting.
                        Text(group.name).font(.headline)
                        Text("\(group.count)").font(.subheadline).foregroundStyle(.secondary)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                Spacer(minLength: 4)
                // Tucked onto the header line at caption size so it no longer
                // spends a row of panel height on a rarely used control.
                if !collapsed, group.rows.count > previewLimit {
                    Button { toggleShowAll(group.name) } label: {
                        HStack(spacing: 3) {
                            Image(systemName: showAll ? "chevron.up" : "chevron.down")
                            Text(showAll ? "Show less" : "Show all \(group.rows.count)")
                        }
                        .font(.caption)
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(.secondary)
                }
            }
            if !rows.isEmpty {
                // A muted hairline under the harness chevron plus a 29 pt inset
                // makes the rows read as children without competing with text.
                // A folded harness keeps that guide with one compact row.
                HStack(alignment: .top, spacing: 0) {
                    Rectangle()
                        .fill(Color.secondary.opacity(0.12))
                        .frame(width: 1)
                        .padding(.leading, 8)
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(rows) { row in
                            SessionRowView(row: row, onDetail: onDetail,
                                           compact: collapsed)
                                .padding(.leading, 20)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    private var groupedSessions: [HarnessGroup] {
        let rows = store.snapshot?.rows ?? []
        let harnesses = Dictionary(grouping: rows) { $0.harness ?? $0.agent }
        return harnesses.map { name, harnessRows in
            HarnessGroup(name: name,
                         rows: harnessRows.sorted { $0.last_activity > $1.last_activity })
        }
        .sorted { $0.name < $1.name }
    }

    private var footer: some View {
        HStack {
            if let status = store.focusStatus ?? store.lastReply {
                Text(status).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            Button { showSettings = true } label: {
                Image(systemName: "gearshape")
            }
            .buttonStyle(.borderless)
            .help("Settings")
            .popover(isPresented: $showSettings) {
                SettingsView(showSubagents: $showSubagents)
                    .environmentObject(store)
                    .frame(width: 310)
            }
            Button("Quit") { NSApp.terminate(nil) }
                .buttonStyle(.borderless).font(.caption)
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
    }
}

/// Small settings popover. All options are local preferences only — nothing
/// here writes to an agent's state or to disk beyond UserDefaults.
struct SettingsView: View {
    @EnvironmentObject var store: SnapshotStore
    @Binding var showSubagents: Bool

    /// Custom binding so flipping the flag refreshes immediately without a
    /// deprecated onChange.
    private var demoBinding: Binding<Bool> {
        Binding(
            get: { UserDefaults.standard.bool(forKey: "demoCards") },
            set: { enabled in
                UserDefaults.standard.set(enabled, forKey: "demoCards")
                store.refresh()
            })
    }

    /// Defaults on for existing installs. Turning it off passes
    /// `--no-chat-questions` to the collector, so no extra message reads happen.
    private var chatBinding: Binding<Bool> {
        Binding(
            get: { UserDefaults.standard.object(forKey: "chatQuestions") as? Bool ?? true },
            set: { enabled in
                UserDefaults.standard.set(enabled, forKey: "chatQuestions")
                store.refresh()
            })
    }

    /// Notification preference is local only. Reads with a default so the
    /// toggle is on for existing installs that have never set the key.
    private var notifyBinding: Binding<Bool> {
        Binding(
            get: { CardNotifier.enabled },
            set: { UserDefaults.standard.set($0, forKey: "cardNotifications") })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Settings").font(.headline)
            Toggle("Show subagent links", isOn: $showSubagents)
            Text("When on, sessions that spawned child agents show a count. "
               + "Click it to expand the child list. The link comes from "
               + "OpenCode's parent/session data and is read-only.")
                .font(.caption).foregroundStyle(.secondary)
            Divider()
            Toggle("Chat question cards", isOn: chatBinding)
            Text("Mirrors a completed OpenCode message that reads like an "
               + "unanswered question. This is a heuristic, not an API approval; "
               + "replies stay explicit and audited. Off means no extra message reads.")
                .font(.caption).foregroundStyle(.secondary)
            Divider()
            Toggle("Card notifications", isOn: notifyBinding)
            Text("Silent notification when a new approval or dangerous-work card "
               + "arrives. Cards already on screen at launch stay quiet, and bursts "
               + "are coalesced into one banner. The menu-bar badge remains the "
               + "fallback if notifications are off.")
                .font(.caption).foregroundStyle(.secondary)
            Button("Send test notification") { CardNotifier.shared.sendTest() }
                .buttonStyle(.borderless).font(.caption)
                .disabled(!notifyBinding.wrappedValue)
            Divider()
            Toggle("Demo cards", isOn: demoBinding)
            Text("Injects six fake decisions (permission, question, chat, Hermes) and two "
               + "fake sessions so you can exercise every card and the detail view. "
               + "DEMO answers stay local — no API call, no file, no audit entry.")
                .font(.caption).foregroundStyle(.secondary)
            Text("Nothing here changes agent state.").font(.caption).foregroundStyle(.tertiary)
        }
        .padding(14)
    }
}

struct Badge: View {
    let text: String
    let color: Color
    var body: some View {
        Text(text)
            .font(.body.bold())
            .padding(.horizontal, 7).padding(.vertical, 3)
            .background(color.opacity(0.12), in: Capsule())
            .foregroundStyle(color)
    }
}

struct HarnessGroup: Identifiable {
    let name: String
    /// Every session for this harness, newest first. The view previews a few
    /// and offers to expand the rest; the harness header can fold it all.
    let rows: [AgentRow]
    var id: String { name }
    var count: Int { rows.count }
}

struct WorkCard: View {
    @EnvironmentObject var store: SnapshotStore
    let row: AgentRow

    var body: some View {
        let tools = (row.active_tools ?? []).filter { $0.dangerous }
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 6) {
                StateGlyph(state: row.state)
                Text(displayTitle(row.agent))
                    .font(.caption.bold())
                    .foregroundStyle(agentColor(row.agent))
                Text(displayTitle(row.title)).font(.body).lineLimit(1)
                Spacer()
            }
            ForEach(tools.prefix(2), id: \.name) { tool in
                HStack(alignment: .top, spacing: 6) {
                    Text(displayTitle(tool.name))
                        .font(.caption.bold())
                        .padding(.horizontal, 6).padding(.vertical, 3)
                        .background(Color.ocDangerous.opacity(0.14), in: Capsule())
                        .foregroundStyle(Color.ocDangerous)
                    Text(tool.detail.isEmpty ? "running" : tool.detail)
                        .font(.system(size: 11, design: .monospaced))
                        .lineLimit(2)
                        .foregroundStyle(.secondary)
                }
            }
            if let approved = row.approved_actions, !approved.isEmpty {
                HStack(spacing: 4) {
                    Image(systemName: "checkmark.seal.fill")
                        .font(.caption).foregroundStyle(Color.ocLive)
                    Text("Saved approvals: " + approved.joined(separator: ", "))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        }
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.ocDangerous.opacity(0.04)))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.ocDangerous.opacity(0.18), lineWidth: 1))
        .contentShape(Rectangle())
        .onTapGesture { store.focus(row) }
        // Keep this one a gesture: the card sits inside no Button container.
    }
}

struct SessionRowView: View {
    @EnvironmentObject var store: SnapshotStore
    // Mirrors the Settings toggle via UserDefaults, so every row stays in sync
    // without passing bindings through the group hierarchy.
    @AppStorage("showSubagents") private var showSubagents = true
    @State private var childrenExpanded = false
    let row: AgentRow
    let onDetail: (AgentRow) -> Void
    // A folded harness shows one quiet row instead of hiding all signal.
    // `var` keeps the memberwise initializer's default so existing callers
    // need no changes.
    var compact: Bool = false

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            // Two sibling Buttons, not a Button inside a Button: the row body
            // focuses the app, the ⓘ opens its detail view. One line only —
            // grouping is carried by the surrounding headers (or omitted for a
            // single-session agent).
            HStack(spacing: 4) {
                Button { store.focus(row) } label: {
                    HStack(spacing: compact ? 6 : 7) {
                        StateGlyph(state: row.state, compact: compact)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(displayTitle(row.title))
                                .font(.body)
                                .foregroundStyle(.primary)
                                .lineLimit(1)
                            if let summary = row.summary?.trimmingCharacters(in: .whitespacesAndNewlines), !summary.isEmpty, summary != displayTitle(row.title) {
                                Text(summary)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .lineLimit(compact ? 1 : 2)
                            }
                        }
                        Spacer(minLength: 4)
                        if let age = row.age {
                            Text(ageText(age))
                                .font(.caption).foregroundStyle(.secondary)
                                .frame(width: 26, alignment: .trailing)
                        }
                        ActivityRing(points: store.history[row.key] ?? [])
                            .frame(width: compact ? 16 : 18, height: compact ? 16 : 18)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                Button { onDetail(row) } label: {
                    Image(systemName: "info.circle")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .frame(width: compact ? 16 : 18, height: compact ? 16 : 18)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Session details")
            }

            // Children are opt-in and collapsed by default. They are a real
            // parent/child link from OpenCode, not an inferred guess. The
            // one-line preview skips them so a folded group stays one line.
            if !compact, showSubagents, let children = row.subagents, !children.isEmpty {
                subagentDisclosure(children)
            }
        }
        .padding(.vertical, compact ? 2 : 3)
    }

    @ViewBuilder
    private func subagentDisclosure(_ children: [Subagent]) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Button {
                withAnimation(.easeInOut(duration: 0.12)) { childrenExpanded.toggle() }
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: childrenExpanded ? "chevron.down" : "chevron.right")
                        .font(.caption)
                    Image(systemName: "arrow.triangle.branch")
                        .font(.caption)
                    Text("\(children.count) subagent\(children.count == 1 ? "" : "s")")
                        .font(.caption)
                    Spacer()
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .foregroundStyle(.secondary)

            if childrenExpanded {
                ForEach(children) { child in
                    Button { store.focus(child) } label: {
                        HStack(spacing: 5) {
                            StateGlyph(state: child.state)
                            Text(displayTitle(child.title)).font(.caption).lineLimit(1)
                            if let tool = child.active_tool, !tool.isEmpty {
                                Text(tool).font(.caption).foregroundStyle(Color.ocDangerous)
                            }
                            Spacer()
                            if let age = child.age {
                                Text(ageText(age)).font(.caption).foregroundStyle(.tertiary)
                            }
                        }
                        .padding(.leading, 8)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
        }
        .padding(.leading, 28)
    }
}

struct StateGlyph: View {
    let state: String
    var compact: Bool = false
    var body: some View {
        ZStack {
            Circle().fill(color.opacity(0.18))
                .frame(width: compact ? 18 : 20, height: compact ? 18 : 20)
            Image(systemName: symbol)
                .font(.system(size: compact ? 9 : 10, weight: .bold))
                .foregroundStyle(color)
        }
        .help(state == "busy" ? "Busy" : state == "waiting" ? "Waiting on you" : "Idle")
    }
    private var symbol: String {
        state == "busy" ? "bolt.fill" : state == "waiting" ? "questionmark" : "circle.fill"
    }
    private var color: Color {
        state == "busy" ? .ocWork : state == "waiting" ? .ocPermission : .secondary
    }
}

/// Compact circular activity monitor. Replaces the old 84×14 horizontal
/// sparkline with an 18×18 dial so the session title gets the width back.
///
/// It reads the same in-memory heat history: 1.0 = busy, 0.75 = waiting,
/// lower = recently idle. The main arc shows current heat; a faint inner arc
/// shows the recent average, so the trend survives the smaller footprint.
struct ActivityRing: View {
    let points: [Double]

    var body: some View {
        Canvas { context, size in
            let center = CGPoint(x: size.width / 2, y: size.height / 2)
            let radius = min(size.width, size.height) / 2 - 2.5
            // 300° gauge with the gap centred at the bottom (6 o'clock).
            let start = 120.0
            let sweep = 300.0
            let samples = Array(points.suffix(40))
            let heat = clamp(samples.last ?? 0)
            let currentColor = tint(for: heat)

            context.stroke(arc(center: center, radius: radius,
                               start: start, sweep: sweep),
                           with: .color(.secondary.opacity(0.15)), lineWidth: 3)

            if heat > 0.001 {
                context.stroke(arc(center: center, radius: radius,
                                   start: start, sweep: sweep * heat),
                               with: .color(currentColor), lineWidth: 3)
            }

            // Recent average as a quiet inner arc: trend without the long line.
            let recent = samples.suffix(8)
            if !recent.isEmpty {
                let avg = clamp(recent.reduce(0, +) / Double(recent.count))
                let inner = radius - 4
                if inner > 1, avg > 0.001 {
                    context.stroke(arc(center: center, radius: inner,
                                       start: start, sweep: sweep * avg),
                                   with: .color(tint(for: avg).opacity(0.5)),
                                   lineWidth: 1.5)
                }
            }

            // Hub dot keeps the ring from reading as a generic status icon.
            let hub = CGRect(x: center.x - 1.5, y: center.y - 1.5, width: 3, height: 3)
            context.fill(Path(ellipseIn: hub), with: .color(currentColor))
        }
        .help("Activity: orange = busy, red = waiting, gray = idle")
    }

    /// Explicit points instead of Path.addArc: no ambiguity about which way
    /// SwiftUI's clockwise flag winds a short vs. long arc.
    private func arc(center: CGPoint, radius: CGFloat,
                     start: Double, sweep: Double) -> Path {
        var path = Path()
        let steps = max(2, Int(sweep / 6))
        for i in 0...steps {
            let degrees = start + sweep * Double(i) / Double(steps)
            let radians = Angle.degrees(degrees).radians
            let point = CGPoint(x: center.x + radius * CGFloat(cos(radians)),
                                y: center.y + radius * CGFloat(sin(radians)))
            if i == 0 { path.move(to: point) } else { path.addLine(to: point) }
        }
        return path
    }

    private func clamp(_ value: Double) -> Double { min(max(value, 0), 1) }

    /// Matches StateGlyph: amber busy, rose waiting, gray when idle.
    private func tint(for heat: Double) -> Color {
        heat >= 0.95 ? .ocWork : heat >= 0.7 ? .ocPermission : .secondary
    }
}
