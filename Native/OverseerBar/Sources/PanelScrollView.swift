import SwiftUI

/// Scroll view that reports its content height so a `MenuBarExtra` window can
/// size itself without a fixed frame.
///
/// `.window` menu bar extras do not give a `ScrollView` a useful intrinsic
/// height. A `.frame(maxHeight:)` alone therefore renders as zero-height (an
/// empty panel). Measuring the content and setting an explicit height keeps the
/// panel short when there is little to show, caps it at `maxHeight`, and still
/// lets a long list scroll. No extra collection or timer work is involved.
struct PanelScrollView<Content: View>: View {
    let maxHeight: CGFloat
    let content: Content

    /// Non-zero initial value so the first frame is never an empty sliver; the
    /// preference update below replaces it before the panel settles.
    @State private var measuredHeight: CGFloat = 240

    init(maxHeight: CGFloat = 640,
         @ViewBuilder content: () -> Content) {
        self.maxHeight = maxHeight
        self.content = content()
    }

    var body: some View {
        ScrollView {
            content
                .background(
                    GeometryReader { proxy in
                        Color.clear
                            .preference(key: PanelContentHeightKey.self,
                                        value: proxy.size.height)
                    }
                )
        }
        .frame(height: min(max(measuredHeight, 1), maxHeight))
        .onPreferenceChange(PanelContentHeightKey.self) { height in
            measuredHeight = height
        }
    }
}

private struct PanelContentHeightKey: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        value = max(value, nextValue())
    }
}
