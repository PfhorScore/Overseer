import SwiftUI

/// In-panel filtered view: only sessions that are busy or waiting on you.
/// It replaces the panel's scrolling list; the main header and footer stay put,
/// so nothing ever pops out of the menu bar UI.
struct ActiveSessionsView: View {
    @EnvironmentObject var store: SnapshotStore
    let onBack: () -> Void
    let onDetail: (AgentRow) -> Void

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
                Image(systemName: "bolt.fill").foregroundStyle(Color.ocWork)
                Text("Active sessions").font(.headline)
                Text("\(active.count)").font(.body).foregroundStyle(.secondary)
                Spacer()
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            Divider()
            PanelScrollView {
                if active.isEmpty {
                    VStack(spacing: 6) {
                        Image(systemName: "checkmark.circle")
                            .font(.title2).foregroundStyle(Color.ocLive)
                        Text("No active sessions").font(.body)
                        Text("Nothing is busy or waiting right now.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity).padding(30)
                } else {
                    ForEach(active) { row in
                        ActiveRowView(row: row, onDetail: onDetail)
                    }
                }
            }
        }
    }

    /// Busy and waiting only — the same work the header count pills describe.
    private var active: [AgentRow] {
        (store.snapshot?.rows ?? [])
            .filter { $0.state == "busy" || $0.state == "waiting" }
            .sorted { $0.last_activity > $1.last_activity }
    }
}

/// One active session. Reuses the panel's glyphs so the two views read the same.
private struct ActiveRowView: View {
    @EnvironmentObject var store: SnapshotStore
    let row: AgentRow
    let onDetail: (AgentRow) -> Void

    /// The metadata line only exists when there are current tool badges.
    /// The old branch icon was a static subagent count that looked like an
    /// expander but did nothing, and left a full row of dead space after it.
    /// Subagents live in the detail view and the main list, where they open.
    private var hasMetadata: Bool {
        !(row.active_tools ?? []).isEmpty
    }

    var body: some View {
        HStack(spacing: 3) {
        Button { store.focus(row) } label: {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 7) {
                    StateGlyph(state: row.state)
                    Text(displayTitle(row.harness ?? row.agent))
                        .font(.caption.bold())
                        .foregroundStyle(agentColor(row.agent))
                    Spacer()
                    if let age = row.age {
                        Text(ageText(age)).font(.caption).foregroundStyle(.secondary)
                    }
                }
                Text(displayTitle(row.title)).font(.body).lineLimit(1)

                if hasMetadata {
                    HStack(spacing: 6) {
                        ForEach((row.active_tools ?? []).prefix(3), id: \.name) { tool in
                            Text(displayTitle(tool.name))
                                .font(.caption.bold())
                                .padding(.horizontal, 6).padding(.vertical, 2)
                                .background(tool.dangerous
                                            ? AnyShapeStyle(Color.ocDangerous.opacity(0.14))
                                            : AnyShapeStyle(.quaternary),
                                            in: Capsule())
                                .foregroundStyle(tool.dangerous ? Color.ocDangerous : .secondary)
                        }
                        Spacer()
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 12).padding(.vertical, 11)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)

        Button { onDetail(row) } label: {
            Image(systemName: "info.circle")
                .font(.caption).foregroundStyle(.secondary)
                .frame(width: 18, height: 18)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("Session details")
        .padding(.trailing, 9)
        }
    }
}
