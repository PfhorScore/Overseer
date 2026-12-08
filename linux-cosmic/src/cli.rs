use crate::model::{Approval, Row, Settings, Snapshot};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::process::Stdio;
use tokio::io::AsyncWriteExt;
use tokio::process::Command;

/// Locate the Overseer project root (where overseer_core/ lives).
fn project_root() -> PathBuf {
    if let Ok(v) = std::env::var("OVERSEER_PROJECT_ROOT") {
        if !v.is_empty() {
            return PathBuf::from(v);
        }
    }
    // linux-cosmic/ is inside the repo: <root>/linux-cosmic/ -> <root>
    let here = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    here.parent()
        .unwrap_or(&here)
        .parent()
        .unwrap_or(&here)
        .to_path_buf()
}

fn python() -> String {
    std::env::var("OVERSEER_PYTHON").unwrap_or_else(|_| "python3".into())
}

/// Run `python3 -m overseer_core.cli <args...>` and capture stdout as a string.
async fn run_cli(args: &[String]) -> Result<String, String> {
    let root = project_root();
    let mut cmd = Command::new(python());
    cmd.args(args)
        .current_dir(&root)
        .env("PYTHONPATH", &root)
        .env("HOME", std::env::var("HOME").unwrap_or_else(|_| ".".into()))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    let out = cmd
        .output()
        .await
        .map_err(|e| format!("failed to run overseer cli: {e}"))?;

    let stdout = String::from_utf8_lossy(&out.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();

    if !stdout.is_empty() {
        return Ok(stdout);
    }
    if out.status.success() {
        Ok(String::new())
    } else {
        Err(if stderr.is_empty() {
            format!("cli exit {}", out.status)
        } else {
            stderr
        })
    }
}

/// Run a small python `-c` snippet (used for focus command resolution / audit).
async fn run_python(script: &str, script_args: &[String]) -> Result<String, String> {
    let root = project_root();
    let mut cmd = Command::new(python());
    cmd.arg("-c")
        .arg(script)
        .args(script_args)
        .current_dir(&root)
        .env("PYTHONPATH", &root)
        .env("HOME", std::env::var("HOME").unwrap_or_else(|_| ".".into()))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    let out = cmd
        .output()
        .await
        .map_err(|e| format!("failed to run python: {e}"))?;

    let stdout = String::from_utf8_lossy(&out.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();

    if !stdout.is_empty() {
        return Ok(stdout);
    }
    if out.status.success() {
        Ok(String::new())
    } else {
        Err(if stderr.is_empty() {
            format!("python exit {}", out.status)
        } else {
            stderr
        })
    }
}

/// Fetch the full snapshot (rows + approvals) from the collector.
pub async fn fetch_snapshot(settings: &Settings) -> Result<Snapshot, String> {
    let mut args = vec![
        "-m".into(),
        "overseer_core.cli".into(),
        "--json".into(),
        "--approvals".into(),
    ];
    if !settings.chat_questions {
        args.push("--no-chat-questions".into());
    }
    let out = run_cli(&args).await?;
    serde_json::from_str::<Snapshot>(&out).map_err(|e| {
        format!(
            "bad snapshot: {e}: {}",
            out.chars().take(200).collect::<String>()
        )
    })
}

/// Reply to a permission / hermes_approval with a choice (once / always / reject).
pub async fn reply_choice(
    a: &Approval,
    choice: &str,
    generation: Option<i64>,
) -> Result<String, String> {
    if a.id.starts_with("demo-") {
        return Ok("Demo card — not sent".into());
    }
    let mut args = vec![
        "-m".into(),
        "overseer_core.cli".into(),
        "--reply-session".into(),
        a.session_id.clone(),
        "--reply-id".into(),
        a.id.clone(),
        "--reply-kind".into(),
        a.kind.clone(),
        "--reply-choice".into(),
        choice.to_string(),
    ];
    if let Some(g) = generation {
        args.push("--reply-generation".into());
        args.push(g.to_string());
    }
    let out = run_cli(&args).await?;
    let v: Value = serde_json::from_str(&out).unwrap_or(json!({"ok": false, "error": out}));
    if v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false) {
        Ok("Sent".into())
    } else {
        Err(v.get("error").and_then(|x| x.as_str()).unwrap_or("failed").to_string())
    }
}

/// Reply to a chat question with free text.
pub async fn reply_text(a: &Approval, text: String) -> Result<String, String> {
    if a.id.starts_with("demo-") {
        return Ok("Demo card — not sent".into());
    }
    if text.trim().is_empty() {
        return Err("Reply was empty — not sent".into());
    }
    let mut args = vec![
        "-m".into(),
        "overseer_core.cli".into(),
        "--reply-session".into(),
        a.session_id.clone(),
        "--reply-id".into(),
        a.id.clone(),
        "--reply-kind".into(),
        a.kind.clone(),
        "--reply-choice".into(),
        text,
    ];
    if let Some(g) = a.generation {
        args.push("--reply-generation".into());
        args.push(g.to_string());
    }
    let out = run_cli(&args).await?;
    let v: Value = serde_json::from_str(&out).unwrap_or(json!({"ok": false, "error": out}));
    if v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false) {
        Ok("Sent".into())
    } else {
        Err(v.get("error").and_then(|x| x.as_str()).unwrap_or("failed").to_string())
    }
}

/// Reply to a form question with key/value answers.
pub async fn reply_form(
    a: &Approval,
    answers: &BTreeMap<String, String>,
) -> Result<String, String> {
    if a.id.starts_with("demo-") {
        return Ok("Demo card — not sent".into());
    }
    let obj: serde_json::Map<String, Value> = answers
        .iter()
        .filter(|(_, v)| !v.trim().is_empty())
        .map(|(k, v)| (k.clone(), Value::String(v.clone())))
        .collect();
    if obj.is_empty() {
        return Err("No answer values — not sent".into());
    }
    let args = vec![
        "-m".into(),
        "overseer_core.cli".into(),
        "--reply-session".into(),
        a.session_id.clone(),
        "--reply-id".into(),
        a.id.clone(),
        "--reply-kind".into(),
        "form".into(),
        "--reply-answer".into(),
        Value::Object(obj).to_string(),
    ];
    let out = run_cli(&args).await?;
    let v: Value = serde_json::from_str(&out).unwrap_or(json!({"ok": false, "error": out}));
    if v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false) {
        Ok("Sent".into())
    } else {
        Err(v.get("error").and_then(|x| x.as_str()).unwrap_or("failed").to_string())
    }
}

/// Resolve a safe focus command via `overseer_core.platform.focus_command`.
/// Returns (cmd, label) or an error string if the target is blocked/unmapped.
pub async fn resolve_focus(target: &FocusTarget) -> Result<(Vec<String>, String), String> {
    let script = "import json,sys\nfrom overseer_core.platform import focus_command, load_focus_map, describe_focus\nt=json.loads(sys.argv[1])\ncmd=focus_command(t, load_focus_map())\nprint(json.dumps({'cmd':cmd,'label':describe_focus(t)}))";
    let target_json = serde_json::to_string(target).map_err(|e| e.to_string())?;
    let out = run_python(script, &[target_json]).await?;
    let v: Value =
        serde_json::from_str(&out).map_err(|e| format!("bad focus response: {e}"))?;
    let cmd = v
        .get("cmd")
        .and_then(|x| x.as_array())
        .cloned()
        .unwrap_or_default();
    let label = v
        .get("label")
        .and_then(|x| x.as_str())
        .unwrap_or("target")
        .to_string();
    if cmd.is_empty() {
        // Audit the blocked focus locally.
        let _ = run_python(
            "import sys; from overseer_core.live import audit_event; audit_event('focus-blocked', ok=False, error='unsafe or unmapped target', target=sys.argv[1])",
            &[label.clone()],
        )
        .await;
        return Err(format!("Blocked unsafe/unmapped focus target: {label}"));
    }
    let args: Vec<String> = cmd
        .iter()
        .filter_map(|x| x.as_str().map(|s| s.to_string()))
        .collect();
    Ok((args, label))
}

/// Spawn a safe focus command (fire-and-forget).
pub async fn spawn_focus(args: &[String], label: &str) -> Result<String, String> {
    if args.is_empty() {
        return Err("No focus command".into());
    }
    let mut c = Command::new(&args[0]);
    c.args(&args[1..])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    c.spawn().map_err(|e| format!("focus failed: {e}"))?;
    // Audit successful focus locally.
    let _ = run_python(
        "import sys; from overseer_core.live import audit_event; audit_event('focus', ok=True, target=sys.argv[1])",
        &[label.to_string()],
    )
    .await;
    Ok(format!("Opened {label}"))
}

/// Copy text to clipboard: try wl-clipboard (Wayland) then xclip (X11).
pub async fn copy_text(text: String) -> Result<String, String> {
    // Check wl-copy first.
    let has_wl = Command::new("sh")
        .arg("-c")
        .arg("command -v wl-copy >/dev/null 2>&1")
        .status()
        .map(|s| s.success())
        .unwrap_or(false);
    if has_wl {
        let mut child = Command::new("wl-copy")
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| e.to_string())?;
        if let Some(mut stdin) = child.stdin.take() {
            stdin.write_all(text.as_bytes()).await.map_err(|e| e.to_string())?;
        }
        let _ = child.wait().await;
        return Ok("Copied".into());
    }
    // Fall back to xclip.
    let has_xclip = Command::new("sh")
        .arg("-c")
        .arg("command -v xclip >/dev/null 2>&1")
        .status()
        .map(|s| s.success())
        .unwrap_or(false);
    if has_xclip {
        let mut child = Command::new("xclip")
            .args(["-selection", "clipboard"])
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| e.to_string())?;
        if let Some(mut stdin) = child.stdin.take() {
            stdin.write_all(text.as_bytes()).await.map_err(|e| e.to_string())?;
        }
        let _ = child.wait().await;
        return Ok("Copied".into());
    }
    Err("No clipboard tool found (install wl-clipboard or xclip)".into())
}

/// Local-only acknowledgement (audited, no agent state change).
pub async fn ack_row(key: &str, session_id: &str, label: &str) -> Result<String, String> {
    let _ = run_python(
        "import sys; from overseer_core.live import audit_event; audit_event('ack-local', ok=True, target=sys.argv[1], request_id='', session_id=sys.argv[2])",
        &[key.to_string(), session_id.to_string()],
    )
    .await;
    Ok(format!("Acknowledged locally: {label}"))
}

/// Send a test desktop notification via notify-send.
pub async fn test_notification() -> Result<String, String> {
    let status = Command::new("notify-send")
        .args(["Overseer test", "If you can read this, notifications work."])
        .status()
        .await
        .map_err(|e| e.to_string())?;
    if status.success() {
        Ok("Test notification sent".into())
    } else {
        Err("notify-send failed".into())
    }
}
