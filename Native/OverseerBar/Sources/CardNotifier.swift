import Foundation
import UserNotifications

/// What kind of card arrived, used only to word the notification. Nothing here
/// reads or changes an agent's state — this is a local presentation concern.
enum CardNoticeKind: String {
    case approval
    case demoApproval
    case work
}

struct CardNotice {
    let id: String
    let kind: CardNoticeKind
    let title: String
    let detail: String
}

/// Quiet, local-only notifications for cards that just arrived.
///
/// Constraints that keep this safe and cheap on an 8 GB machine:
/// - No sound, no buttons, no repeat. A notification never answers anything.
/// - Cards in the first successful snapshot are seeded, so launching with
///   pending work does not produce a burst.
/// - New cards are coalesced into one notification per short burst; a second
///   burst inside the throttle window is delivered once when it closes.
/// - If permission is denied, the menu-bar badge stays the fallback. Nothing
///   is retried or logged noisily.
final class CardNotifier: NSObject, UNUserNotificationCenterDelegate {
    static let shared = CardNotifier()

    private let center = UNUserNotificationCenter.current()
    private let burstWindow: TimeInterval = 8
    private var seen: Set<String> = []
    private var seeded = false
    private var pending: [CardNotice] = []
    private var flushTimer: Timer?
    private var lastDelivery: Date?

    private override init() {
        super.init()
        center.delegate = self
    }

    /// Settings → Card notifications. Defaults on; UserDefaults only.
    static var enabled: Bool {
        UserDefaults.standard.object(forKey: "cardNotifications") as? Bool ?? true
    }

    /// Feed one snapshot's cards. Called every 5 s; the cost is a set
    /// difference over a handful of strings and no extra process or I/O.
    func observe(_ notices: [CardNotice]) {
        guard Self.enabled else { return }
        guard seeded else {
            seeded = true
            seen = Set(notices.map(\.id))
            return
        }
        let fresh = notices.filter { !seen.contains($0.id) }
        guard !fresh.isEmpty else { return }
        // Mark immediately: a card that flaps out of the API cannot re-notify.
        seen.formUnion(fresh.map(\.id))
        pending.append(contentsOf: fresh)
        scheduleFlush()
    }

    /// Manual check from Settings. Bypasses de-dupe and the burst window, but
    /// still honours the user's notification permission.
    func sendTest() {
        deliver([CardNotice(id: "test", kind: .approval,
                            title: "Test", detail: "Overseer notifications are working.")])
    }

    private func scheduleFlush() {
        guard flushTimer == nil else { return }
        let delay: TimeInterval
        if let last = lastDelivery {
            delay = max(0, burstWindow - Date().timeIntervalSince(last))
        } else {
            delay = 0
        }
        flushTimer = Timer.scheduledTimer(withTimeInterval: delay, repeats: false) {
            [weak self] _ in self?.flush()
        }
    }

    private func flush() {
        flushTimer?.invalidate()
        flushTimer = nil
        let batch = pending
        pending.removeAll()
        guard !batch.isEmpty else { return }
        lastDelivery = Date()
        deliver(batch)
    }

    private func deliver(_ batch: [CardNotice]) {
        center.getNotificationSettings { [weak self] settings in
            guard let self else { return }
            switch settings.authorizationStatus {
            case .notDetermined:
                // Prompt only when a card actually arrives, not at launch.
                center.requestAuthorization(options: [.alert]) { granted, _ in
                    guard granted else { return }
                    self.post(batch)
                }
            case .authorized:
                self.post(batch)
            default:
                // Denied, disabled, or provisional: badge remains the fallback.
                break
            }
        }
    }

    private func post(_ batch: [CardNotice]) {
        let approvals = batch.filter { $0.kind != .work }.count
        let work = batch.count - approvals

        let title: String
        if approvals > 0 && work > 0 {
            title = "Overseer · new cards"
        } else if approvals > 0 {
            let allDemo = batch.allSatisfy { $0.kind == .demoApproval }
            if approvals == 1 {
                title = allDemo ? "DEMO approval" : "New approval"
            } else {
                title = allDemo ? "\(approvals) DEMO approvals" : "\(approvals) new approvals"
            }
        } else {
            title = work == 1 ? "Work in flight" : "\(work) work cards"
        }

        let content = UNMutableNotificationContent()
        content.title = title
        content.body = Self.summary(batch)
        content.sound = nil                     // subtle: never makes a sound
        content.threadIdentifier = "overseer.cards"
        if #available(macOS 12, *) {
            content.interruptionLevel = .passive
        }
        let request = UNNotificationRequest(
            identifier: "overseer-\(UUID().uuidString)",
            content: content, trigger: nil)
        center.add(request) { _ in }
    }

    /// One bounded line, so a long shell command cannot become a wall of text.
    private static func summary(_ batch: [CardNotice]) -> String {
        let first = batch[0]
        var line = "\(first.title): \(first.detail)"
        if batch.count > 1 { line += "  +\(batch.count - 1) more" }
        return String(line.prefix(160))
    }

    // MARK: - UNUserNotificationCenterDelegate

    /// Show the banner even when Overseer is the frontmost app (the panel is
    /// open). macOS calls `willPresent`, not the iOS `shouldPresent` variant.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        if #available(macOS 11, *) {
            completionHandler([.banner, .list])
        } else {
            completionHandler([.alert])
        }
    }
}
