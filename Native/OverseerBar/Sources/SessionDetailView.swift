import SwiftUI

/// Color for a harness (Hermes, OpenCode, Claude Code).
private func harnessColor(_ harness: String?) -> Color {
    switch harness {
    case "Hermes": return .ocHermes
    case "OpenCode": return .ocOpenCode
    case "Claude Code": return .ocClaude
    default: return .secondary
    }
}

/// Pages in the session-detail deck. Raw values are stable identifiers; the
/// available set is computed per session so empty sections never appear.
enum DetailSection: String, Identifiable, CaseIterable {
    case session, status, actions, activity, work, context, identity, subagents
    var id: String { rawValue }
}

/// Second-click view for one session. Everything here comes from the snapshot
/// already polled every 5 seconds — no extra process, no new collection work.
/// The main panel stays a triage list; this is where you go to understand why.
struct SessionDetailView: View {
    @EnvironmentObject var store: SnapshotStore
    @State private var sectionIndex = 0
    let row: AgentRow
    let onBack: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Button(action: onBack) {
                    HStack(spacing: 4) {
                        Image(systemName: "chevron.left")
                        Text("Back")
                    }
                    .font(.body)
                }
                .buttonStyle(.plain)
                Spacer(minLength: 4)
                DeckNavigator(items: sections, index: $sectionIndex, color: harnessColor(row.harness))
                Button { store.focus(row) } label: {
                    Label("Focus", systemImage: "arrow.up.right.square")
                }
                .buttonStyle(.borderless)
                .font(.body)
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            Divider()
            PanelScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if !stillPresent {
                        Text("This session has dropped out of the latest snapshot. Values shown are from when you opened it.")
                            .font(.body).foregroundStyle(Color.ocWork)
                    }
                    // Sections are a deck, not a tall stack — one screen, with
                    // ‹ › and dots to skip between them.
                    CardDeck(items: sections, index: $sectionIndex,
                             emptyText: "No details",
                             showsNavigator: false) { section in
                        AnyView(card(for: section))
                    }
                }
                .padding(12)
            }
        }
    }

    // MARK: - Data helpers

    private var tools: [ActiveTool] { row.active_tools ?? [] }
    private var children: [Subagent] { row.subagents ?? [] }
    private var points: [Double] { store.history[row.key] ?? [] }
    private var warnings: [String] { store.snapshot?.warnings ?? [] }

    /// Which sections exist for this particular session. Optional sections are
    /// omitted rather than shown empty, so the deck stays short.
    private var sections: [DetailSection] {
        var result: [DetailSection] = [.session, .status, .actions, .activity]
        if hasWork { result.append(.work) }
        result += [.context, .identity]
        if !children.isEmpty { result.append(.subagents) }
        return result
    }

    @ViewBuilder
    private func card(for section: DetailSection) -> some View {
        switch section {
        case .session: titleCard
        case .status: statusCard
        case .actions: actionsCard
        case .activity: activityCard
        case .work: workCard
        case .context: contextCard
        case .identity: identityCard
        case .subagents: subagentsCard
        }
    }

    private var stillPresent: Bool {
        store.snapshot?.rows.contains { $0.key == row.key } ?? false
    }

    private var hasWork: Bool {
        !row.cwd.isEmpty || !(row.branch ?? "").isEmpty ||
        !tools.isEmpty || !(row.approved_actions ?? []).isEmpty
    }

    private var waitText: String? {
        guard row.state == "waiting", let since = row.wait_since else { return nil }
        return ageText(Int(max(0, Date().timeIntervalSince1970 - since)))
    }

    private func timeText(_ epoch: Double) -> String {
        let formatter = DateFormatter()
        formatter.timeStyle = .short
        return formatter.string(from: Date(timeIntervalSince1970: epoch))
    }

    private func stateColor(_ state: String) -> Color {
        state == "busy" ? .ocWork : state == "waiting" ? .ocPermission : .secondary
    }

    // MARK: - Cards

    private var titleCard: some View {
        DetailCard(title: "Session", icon: "rectangle.stack") {
            Text(displayTitle(row.title)).font(.headline).lineLimit(2)
            if let summary = row.summary?.trimmingCharacters(in: .whitespacesAndNewlines), !summary.isEmpty {
                Text(summary)
                    .font(.body)
                    .foregroundStyle(.secondary)
                    .lineLimit(4)
            }
            // The machine string lives here, verbatim — the list is for
            // humans, this view is for diagnosis.
            if row.title != displayTitle(row.title) {
                line("Raw title", row.title, mono: true)
            }
            HStack(spacing: 6) {
                Badge(text: row.harness ?? row.agent, color: agentColor(row.agent))
                Badge(text: row.agent_kind ?? row.agent, color: .secondary)
            }
        }
    }

    private var statusCard: some View {
        DetailCard(title: "Status", icon: "waveform.path.ecg") {
            HStack(spacing: 7) {
                StateGlyph(state: row.state)
                Text(displayTitle(row.state))
                    .font(.subheadline.bold()).foregroundStyle(stateColor(row.state))
                Text("level: \(row.level)")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
            }
            line("Age", row.age.map { ageText($0) } ?? "—")
            if let wait = waitText { line("Waiting", wait) }
            line("Last activity", timeText(row.last_activity))
            if let error = row.error, !error.isEmpty {
                line("Error", error)
                if let at = row.error_at { line("Error at", timeText(at)) }
            }
        }
    }

    /// Explicit session actions. Every button names its exact target above the
    /// controls; focus/copy/ack write one local audit line and never answer an
    /// agent prompt. Acknowledgements are in-memory only.
    private var actionsCard: some View {
        let sessionID = row.extra?.session_id ?? row.key
        return DetailCard(title: "Actions", icon: "hand.point.up.left.fill") {
            line("Session ID", sessionID, mono: true)
            if let target = row.focus {
                if target.kind == "url" {
                    line("Open", target.value, mono: true)
                } else if let bundle = target.bundle_id {
                    line("Activate", bundle, mono: true)
                }
            }
            HStack(spacing: 8) {
                Button { store.focus(row) } label: {
                    Label("Focus", systemImage: "arrow.up.right.square")
                }
                Button { store.copySessionID(row) } label: {
                    Label("Copy ID", systemImage: "doc.on.doc")
                }
                Spacer()
            }
            .font(.caption)
            Button { store.acknowledge(row) } label: {
                Label(store.acknowledgedSessions.contains(sessionID)
                      ? "Acknowledged locally" : "Acknowledge locally",
                      systemImage: store.acknowledgedSessions.contains(sessionID)
                      ? "checkmark.circle.fill" : "checkmark.circle")
            }
            .buttonStyle(.borderless)
            .font(.caption)
            .disabled(store.acknowledgedSessions.contains(sessionID))
            Text("Acknowledging changes nothing in OpenCode or Hermes; it only records a local note.")
                .font(.caption2).foregroundStyle(.tertiary)
        }
    }

    private var activityCard: some View {
        DetailCard(title: "Activity", icon: "chart.xyaxis.line") {
            HStack(spacing: 12) {
                ActivityRing(points: points)
                    .frame(width: 56, height: 56)
                VStack(alignment: .leading, spacing: 4) {
                    Text("Current heat + recent trend")
                        .font(.caption).foregroundStyle(.secondary)
                    Text(points.count > 1
                         ? "\(points.count) samples · 5s apart · ~\(ageText(points.count * 5)) history"
                         : "Collecting activity…")
                        .font(.caption).foregroundStyle(.tertiary)
                    Text("busy 1.0 · waiting 0.75 · idle fades with age")
                        .font(.caption).foregroundStyle(.tertiary)
                }
                Spacer(minLength: 0)
            }
            if points.count > 1 {
                HistoryChart(points: points, color: harnessColor(row.harness))
                    .frame(height: 64)
            }
        }
    }

    private var workCard: some View {
        DetailCard(title: "Work", icon: "hammer") {
            if !row.cwd.isEmpty { line("Folder", row.cwd, mono: true) }
            if let branch = row.branch, !branch.isEmpty { line("Branch", branch, mono: true) }
            ForEach(tools, id: \.name) { tool in
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(displayTitle(tool.name))
                            .font(.caption.bold()).foregroundStyle(tool.dangerous ? Color.ocDangerous : Color.secondary)
                        if tool.dangerous { Badge(text: "Dangerous", color: Color.ocDangerous) }
                    }
                    Text(tool.detail.isEmpty ? "running" : tool.detail)
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
            }
            if let approved = row.approved_actions, !approved.isEmpty {
                line("Allow rules", approved.joined(separator: ", "))
            }
        }
    }

    private var contextCard: some View {
        DetailCard(title: "Context & limits", icon: "number") {
            line("Tokens", String(format: "%lld", row.context_tokens))
            if let thresholds = store.snapshot?.thresholds {
                line("Stale warn", ageText(Int(thresholds.warn)))
                line("Stale late", ageText(Int(thresholds.limit)))
            }
            line("Source", row.source, mono: true)
            if !warnings.isEmpty {
                ForEach(warnings, id: \.self) { warning in
                    Text(warning).font(.caption).foregroundStyle(Color.ocWork)
                }
            }
        }
    }

    private var identityCard: some View {
        DetailCard(title: "Identity", icon: "fingerprint") {
            line("Harness", row.harness ?? row.agent)
            line("Agent", row.agent_kind ?? row.agent)
            if let role = row.extra?.role, !role.isEmpty { line("Role", role) }
            if let session = row.extra?.session_id, !session.isEmpty {
                line("Session ID", session, mono: true)
            }
            if let last = row.extra?.last_type, !last.isEmpty { line("Last type", last, mono: true) }
            if let running = row.extra?.running_tool, !running.isEmpty { line("Running", running) }
            if let heuristic = row.extra?.heuristic {
                line("State source", heuristic ? "local heuristic" : "collector state")
            }
        }
    }

    private var subagentsCard: some View {
        DetailCard(title: "Subagents (\(children.count))", icon: "arrow.triangle.branch") {
            ForEach(children) { child in
                Button { store.focus(child) } label: {
                    HStack(spacing: 6) {
                        StateGlyph(state: child.state)
                        Text(child.agent_kind).font(.caption.bold()).foregroundStyle(.secondary)
                        Text(displayTitle(child.title)).font(.caption).lineLimit(1)
                        Spacer()
                        if let age = child.age {
                            Text(ageText(age)).font(.caption).foregroundStyle(.tertiary)
                        }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                if let tool = child.active_tool, !tool.isEmpty {
                    Text(tool).font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(Color.ocDangerous).padding(.leading, 20)
                }
            }
        }
    }

    /// Label/value pair with a fixed label column so cards scan cleanly.
    @ViewBuilder
    private func line(_ label: String, _ value: String, mono: Bool = false) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(label).font(.caption).foregroundStyle(.tertiary)
                .frame(width: 74, alignment: .leading)
            Text(value)
                .font(mono ? Font.system(size: 11, design: .monospaced) : Font.caption)
                .foregroundStyle(.primary).textSelection(.enabled)
                .lineLimit(mono ? 1 : 2)
            Spacer(minLength: 0)
        }
    }
}

/// Quiet card container shared by the detail sections.
struct DetailCard<Content: View>: View {
    let title: String
    let icon: String
    let content: Content

    init(title: String, icon: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.icon = icon
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Image(systemName: icon).foregroundStyle(.secondary)
                Text(title).font(.body.bold()).foregroundStyle(.secondary)
                Spacer()
            }
            content
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 10).fill(.quaternary.opacity(0.22)))
    }
}

/// The full-width history chart lives only in the detail view. The main list
/// keeps the 18px ring; this is where the trend is actually readable.
struct HistoryChart: View {
    let points: [Double]
    let color: Color

    var body: some View {
        Canvas { context, size in
            guard points.count > 1 else { return }
            // Quiet 25/50/75% grid so the line has a reference.
            for fraction in [0.25, 0.5, 0.75] {
                let y = size.height * (1 - CGFloat(fraction))
                var guide = Path()
                guide.move(to: CGPoint(x: 0, y: y))
                guide.addLine(to: CGPoint(x: size.width, y: y))
                context.stroke(guide, with: .color(.secondary.opacity(0.10)), lineWidth: 1)
            }
            let step = size.width / CGFloat(points.count - 1)
            var line = Path()
            var area = Path()
            for (index, value) in points.enumerated() {
                let x = CGFloat(index) * step
                let y = size.height - CGFloat(min(max(value, 0), 1)) * size.height
                if index == 0 {
                    line.move(to: CGPoint(x: x, y: y))
                    area.move(to: CGPoint(x: x, y: size.height))
                    area.addLine(to: CGPoint(x: x, y: y))
                } else {
                    line.addLine(to: CGPoint(x: x, y: y))
                    area.addLine(to: CGPoint(x: x, y: y))
                }
            }
            area.addLine(to: CGPoint(x: size.width, y: size.height))
            area.closeSubpath()
            context.fill(area, with: .color(color.opacity(0.10)))
            context.stroke(line, with: .color(color), lineWidth: 1.5)
        }
    }
}
