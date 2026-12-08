import Foundation

struct Snapshot: Codable {
    let collected_at: Double
    let thresholds: Thresholds
    let counts: Counts
    let warnings: [String]
    let rows: [AgentRow]
    let approvals: [Approval]?
    let approval_error: String?
}

struct Thresholds: Codable {
    let warn: Double
    let limit: Double
}

struct Counts: Codable {
    let busy: Int
    let waiting: Int
    let idle: Int
}

struct Focus: Codable {
    let kind: String
    let value: String
    let bundle_id: String?
}

/// A compact child session, attached to its parent by the collector.
/// Children are never top-level rows; the panel hides them behind a disclosure
/// and the user can switch the whole feature off in Settings.
struct Subagent: Codable, Identifiable {
    let key: String
    let session_id: String
    let title: String
    let agent_kind: String
    let state: String
    let last_activity: Double
    let age: Int?
    let active_tool: String?
    let focus: Focus?

    var id: String { key }
}

struct ActiveTool: Codable {
    let name: String
    let detail: String
    let dangerous: Bool
}

/// Collector-specific fields already present in the JSON. Decoded as a typed
/// shape because Swift's Codable cannot decode arbitrary `[String: Any]`.
/// Every field is optional: Hermes and OpenCode populate different subsets.
struct RowExtra: Codable {
    let session_id: String?
    let role: String?
    let heuristic: Bool?
    let running_tool: String?
    let last_type: String?
    let subagent_count: Int?
}

struct AgentRow: Codable, Identifiable {
    var id: String { key }
    let key: String
    let agent: String
    let title: String
    let summary: String?
    let state: String
    let level: String
    let last_activity: Double
    let age: Int?
    let context_tokens: Int
    let cwd: String
    let branch: String?
    let wait_since: Double?
    let error: String?
    let error_at: Double?
    let focus: Focus?
    let source: String
    let harness: String?
    let agent_kind: String?
    let active_tools: [ActiveTool]?
    let approved_actions: [String]?
    let subagents: [Subagent]?
    let extra: RowExtra?
}

/// One editable field in an OpenCode question form. The API accepts strings,
/// numbers, booleans, and string arrays; the card builds the exact JSON value.
struct FormOption: Codable, Identifiable {
    let value: String
    let label: String
    var id: String { value }
}

struct FormField: Codable, Identifiable {
    let key: String
    let title: String
    let detail: String
    let type: String
    let options: [FormOption]?
    let multi: Bool?
    let required: Bool?

    var id: String { key }
}

/// A pending decision. `kind` comes from the collector: permission (OpenCode
/// tool approval), form (OpenCode question), chat (heuristic unanswered chat
/// question), hermes_approval, or hermes_clarify.
struct Approval: Codable, Identifiable {
    let requestId: String
    let sessionId: String
    let agent: String
    let action: String
    let kind: String?
    let resources: [String]
    let description: String
    let choices: [String]?
    let generation: Int?
    let allowPermanent: Bool?
    let fields: [FormField]?
    let created: Double?
    let age: Int?

    var id: String { requestId }
    var replyKind: String { kind ?? "permission" }
    var isDemo: Bool { requestId.hasPrefix("demo-") }

    enum CodingKeys: String, CodingKey {
        case requestId = "id"
        case sessionId = "session_id"
        case agent, action, kind, resources, description, choices, generation
        case allowPermanent = "allow_permanent"
        case fields, created, age
    }
}

/// JSON value used only to build a form reply. Encodable (not Decodable)
/// because the app never reads an answer back from the collector.
enum AnswerValue: Encodable {
    case string(String)
    case number(Double)
    case bool(Bool)
    case strings([String])

    func encode(to encoder: Encoder) throws {
        var box = encoder.singleValueContainer()
        switch self {
        case .string(let value): try box.encode(value)
        case .number(let value): try box.encode(value)
        case .bool(let value): try box.encode(value)
        case .strings(let value): try box.encode(value)
        }
    }
}

struct ReplyResult: Codable {
    let ok: Bool
    let error: String
    let kind: String?
}
