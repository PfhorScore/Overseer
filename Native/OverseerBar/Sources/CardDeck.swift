import SwiftUI

/// Compact `‹ 2/3 › •••` control. Separated from CardDeck so a section header
/// can host it on the same line as its title, instead of adding a second row.
struct DeckNavigator<Item: Identifiable>: View {
    let items: [Item]
    @Binding var index: Int
    let color: Color

    var body: some View {
        HStack(spacing: 3) {
            Button { move(-1) } label: {
                Image(systemName: "chevron.left").font(.caption)
            }
            .frame(width: 16, height: 16)
            .accessibilityLabel("Previous card")
            .help("Previous card")

            Text(items.isEmpty ? "0/0" : "\(safeIndex + 1)/\(items.count)")
                .font(.caption.monospacedDigit())
                .foregroundStyle(.secondary)

            Button { move(1) } label: {
                Image(systemName: "chevron.right").font(.caption)
            }
            .frame(width: 16, height: 16)
            .accessibilityLabel("Next card")
            .help("Next card")

            if items.count > 1 {
                HStack(spacing: 1) {
                    ForEach(Array(items.indices), id: \.self) { i in
                        Button { index = i } label: {
                            Circle()
                                .fill(i == safeIndex
                                      ? color
                                      : Color.secondary.opacity(0.28))
                                .frame(width: 4, height: 4)
                        }
                        .frame(width: 12, height: 16)
                        .buttonStyle(.plain)
                        .accessibilityLabel("Card \(i + 1) of \(items.count)")
                        .help("Card \(i + 1) of \(items.count)")
                    }
                }
                .padding(.leading, 1)
            }
        }
        .buttonStyle(.borderless)
    }

    private func move(_ delta: Int) {
        guard items.count > 1 else { return }
        index = (safeIndex + delta + items.count) % items.count
    }

    private var safeIndex: Int {
        guard !items.isEmpty else { return 0 }
        return min(max(index, 0), items.count - 1)
    }
}

/// One card at a time. The card sizes itself; the navigator is optional so the
/// owning section's header line can render it instead of a row underneath.
struct CardDeck<Item: Identifiable, Content: View>: View {
    let items: [Item]
    let emptyText: String
    @Binding var index: Int
    let showsNavigator: Bool
    let navigatorColor: Color?
    let content: (Item) -> Content

    init(items: [Item], index: Binding<Int>, emptyText: String = "Nothing here",
         showsNavigator: Bool = true,
         navigatorColor: Color? = nil,
         @ViewBuilder content: @escaping (Item) -> Content) {
        self.items = items
        self.emptyText = emptyText
        self._index = index
        self.showsNavigator = showsNavigator
        self.navigatorColor = navigatorColor
        self.content = content
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            if items.isEmpty {
                Text(emptyText)
                    .font(.caption).foregroundStyle(.tertiary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 8)
            } else {
                content(items[safeIndex])
                    .frame(maxWidth: .infinity, alignment: .leading)

                if showsNavigator {
                    DeckNavigator(items: items, index: $index, color: navigatorColor ?? .ocOpenCode)
                }
            }
        }
    }

    /// Clamped on read rather than via onChange: the snapshot replaces items
    /// wholesale every 5 s, so a stale index must never crash.
    private var safeIndex: Int {
        guard !items.isEmpty else { return 0 }
        return min(max(index, 0), items.count - 1)
    }
}
