import SwiftUI

/// Focused in-panel view for every pending decision: OpenCode permissions and
/// questions, plus Hermes approvals and clarify prompts. Reuses `ApprovalCard`
/// so the answer path is identical to the main panel: exact target, one click,
/// re-check in the collector, and a local audit line.
struct ApprovalRequestsView: View {
    @EnvironmentObject var store: SnapshotStore
    @State private var index = 0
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
                Image(systemName: "hand.raised.fill").foregroundStyle(Color.ocPermission)
                Text("Pending decisions").font(.headline)
                Text("\(approvals.count)").font(.body).foregroundStyle(.secondary)
                Spacer()
                DeckNavigator(items: approvals, index: $index, color: .ocPermission)
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            Divider()
            PanelScrollView {
                if let error = store.error {
                    Text(error).font(.caption).foregroundStyle(Color.ocWork).padding(10)
                }
                if approvals.isEmpty {
                    VStack(spacing: 6) {
                        Image(systemName: "checkmark.circle")
                            .font(.title2).foregroundStyle(Color.ocLive)
                        Text("No pending decisions").font(.body)
                        Text("OpenCode or Hermes will appear here when they need you.")
                            .font(.caption).foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity).padding(30)
                } else {
                    // One request per slot. Answering removes it from the next
                    // poll, so the same slot advances to the next request.
                    CardDeck(items: approvals, index: $index,
                             showsNavigator: false) { approval in
                        ApprovalCard(approval: approval)
                    }
                    .padding(.horizontal, 12)
                }
            }
        }
    }

    private var approvals: [Approval] { store.snapshot?.approvals ?? [] }
}
