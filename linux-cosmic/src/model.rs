use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;

/// Top-level snapshot returned by `python3 -m overseer_core.cli --json --approvals`.
#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct Snapshot {
    #[serde(default)]
    pub rows: Vec<Row>,
    #[serde(default)]
    pub approvals: Vec<Approval>,
    #[serde(default)]
    pub approval_error: Option<String>,
    #[serde(default)]
    pub warnings: Vec<String>,
    #[serde(default)]
    pub counts: Option<Counts>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct Counts {
    #[serde(default)]
    pub busy: i64,
    #[serde(default)]
    pub waiting: i64,
    #[serde(default)]
    pub idle: i64,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct Row {
    #[serde(default)]
    pub key: String,
    #[serde(default)]
    pub agent: String,
    #[serde(default)]
    pub harness: String,
    #[serde(default)]
    pub agent_kind: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub age: Option<i64>,
    #[serde(default)]
    pub last_activity: f64,
    #[serde(default)]
    pub wait_since: Option<f64>,
    pub context_tokens: Option<i64>,
    #[serde(default)]
    pub cwd: String,
    #[serde(default)]
    pub branch: String,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub error: Option<String>,
    pub focus: Option<FocusTarget>,
    #[serde(default)]
    pub active_tools: Vec<ActiveTool>,
    #[serde(default)]
    pub approved_actions: Vec<String>,
    #[serde(default)]
    pub subagents: Vec<Subagent>,
    #[serde(default)]
    pub extra: BTreeMap<String, serde_json::Value>,
    #[serde(default)]
    pub session_id: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct ActiveTool {
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub detail: String,
    #[serde(default)]
    pub dangerous: bool,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct Subagent {
    #[serde(default)]
    pub key: String,
    #[serde(default)]
    pub session_id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub agent_kind: String,
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub age: Option<i64>,
    #[serde(default)]
    pub active_tool: String,
    pub focus: Option<FocusTarget>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct FocusTarget {
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub value: String,
    pub bundle_id: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct Approval {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub session_id: String,
    #[serde(default)]
    pub agent: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub action: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub resources: Vec<String>,
    #[serde(default)]
    pub options: Vec<String>,
    #[serde(default)]
    pub fields: Vec<FormField>,
    pub generation: Option<i64>,
    pub age: Option<i64>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct FormField {
    #[serde(default)]
    pub key: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub r#type: String,
    #[serde(default)]
    pub required: bool,
    #[serde(default)]
    pub options: Vec<FormOption>,
    #[serde(default)]
    pub multi: bool,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct FormOption {
    #[serde(default)]
    pub value: String,
    #[serde(default)]
    pub label: String,
}

/// Persisted user settings (XDG config dir).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Settings {
    pub show_subagents: bool,
    pub chat_questions: bool,
    pub demo_cards: bool,
    pub notifications: bool,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            show_subagents: true,
            chat_questions: true,
            demo_cards: false,
            notifications: false,
        }
    }
}

impl Settings {
    pub fn path() -> PathBuf {
        dirs::config_dir()
            .unwrap_or_else(|| PathBuf::from("."))
            .join("overseer-menubar")
            .join("settings.json")
    }

    pub fn load() -> Self {
        fs::read_to_string(Self::path())
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default()
    }

    pub fn save(&self) -> Result<(), String> {
        let p = Self::path();
        if let Some(parent) = p.parent() {
            fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        fs::write(p, serde_json::to_string_pretty(self).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())
    }
}

pub fn age_text(age: Option<i64>) -> String {
    let Some(s) = age else {
        return "?".into();
    };
    if s < 60 {
        format!("{}s", s)
    } else if s < 3600 {
        format!("{}m", s / 60)
    } else if s < 86400 {
        format!("{}h", s / 3600)
    } else {
        format!("{}d", s / 86400)
    }
}

/// Rendered display title with truncation.
pub fn display_title(title: &str) -> String {
    let t = title.trim();
    if t.is_empty() {
        "Session".into()
    } else if t.len() > 90 {
        format!("{}…", &t[..89])
    } else {
        t.into()
    }
}

/// Heuristic summary fallback: if summary is empty or equals title, return empty.
pub fn summary_line(row: &Row) -> Option<String> {
    let s = row.summary.trim();
    if s.is_empty() || s.eq_ignore_ascii_case(&row.title) {
        None
    } else {
        Some(s.chars().take(140).collect())
    }
}

pub fn demo_row() -> Row {
    Row {
        key: "demo:danger-1".into(),
        agent: "opencode".into(),
        harness: "OpenCode".into(),
        agent_kind: "build".into(),
        title: "Demo dangerous work".into(),
        summary: "Running shell: rm -rf build/".into(),
        state: "busy".into(),
        age: Some(25),
        last_activity: 0.0,
        active_tools: vec![ActiveTool {
            name: "shell".into(),
            detail: "rm -rf build/".into(),
            dangerous: true,
        }],
        ..Default::default()
    }
}

pub fn demo_approvals() -> Vec<Approval> {
    vec![
        Approval {
            id: "demo-perm-1".into(),
            session_id: "demo-session-1".into(),
            agent: "opencode".into(),
            kind: "permission".into(),
            action: "read".into(),
            resources: ["/Users/demo/project/README.md".into()].to_vec(),
            description: "Read project README (demo)".into(),
            ..Default::default()
        },
        Approval {
            id: "demo-chat-3".into(),
            session_id: "demo-session-3".into(),
            agent: "opencode".into(),
            kind: "chat".into(),
            action: "Session: Overseer demo".into(),
            description: "Should I also add a Linux settings panel? (demo)".into(),
            ..Default::default()
        },
        Approval {
            id: "demo-hermes-4".into(),
            session_id: "demo-session-4".into(),
            agent: "hermes".into(),
            kind: "hermes_clarify".into(),
            action: "Hermes question".into(),
            description: "Which option should I use? (demo)".into(),
            options: ["Option A".into(), "Option B".into()].to_vec(),
            generation: Some(1),
            ..Default::default()
        },
    ]
}
