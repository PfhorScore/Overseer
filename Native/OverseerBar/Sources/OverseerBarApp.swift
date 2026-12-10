import SwiftUI
import AppKit

@main
struct OverseerBarApp: App {
    @StateObject private var store = SnapshotStore()

    var body: some Scene {
        MenuBarExtra {
            PanelView().environmentObject(store)
        } label: {
            MenuBarLabel().environmentObject(store)
        }
        .menuBarExtraStyle(.window)
    }
}

struct MenuBarLabel: View {
    @EnvironmentObject var store: SnapshotStore

    var body: some View {
        // Count badge is the fallback signal when notifications are off or missed.
        // Tint alone is not enough when the menu bar is crowded.
        HStack(spacing: 3) {
            Image("MenuBarIcon")
                .renderingMode(.template)
                .foregroundStyle(tint)
            if badge > 0 {
                Text("\(badge)")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(tint)
            }
        }
    }

    private var approvals: Int { store.snapshot?.approvals?.count ?? 0 }
    private var dangerous: Int {
        (store.snapshot?.rows ?? []).filter { row in
            (row.active_tools ?? []).contains { $0.dangerous }
        }.count
    }
    private var badge: Int {
        if approvals > 0 { return approvals }
        if dangerous > 0 { return dangerous }
        let counts = store.snapshot?.counts
        return (counts?.waiting ?? 0) + (counts?.busy ?? 0)
    }
    private var tint: Color {
        if approvals > 0 { return .ocPermission }
        if dangerous > 0 { return .ocWork }
        return .primary
    }
}
