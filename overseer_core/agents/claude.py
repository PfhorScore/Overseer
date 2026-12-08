"""Claude Code sessions from local transcripts. Read-only, bounded.

Claude stores session transcripts as JSONL files under ~/.claude/projects/<encoded-cwd>/<session-id>.jsonl
Each line is a message with role, content, tool_use blocks, etc.
"""

import glob
import json
import os
import time
from typing import List

from ..model import FocusTarget, Row, State
from ..proc import ProcessSnapshot


CLAUDE_DIR = os.path.expanduser("~/.claude/projects")
_MAX_AGE = 24 * 3600
_STALE_AFTER = 8 * 3600
_MAX_ROWS = 12

_DANGEROUS = {
    "bash", "write", "edit", "patch", "delete", "remove", "mv", "cp",
    "browser", "fetch", "webfetch", "task", "delegate",
}


def _detail(raw_args):
    """One short human-readable line from a tool's input object."""
    if not isinstance(raw_args, dict):
        return ""
    for key in ("command", "cmd", "path", "file_path", "filename", "url", "query", "prompt", "description"):
        value = raw_args.get(key)
        if value:
            return str(value).replace("\n", " ").strip()[:160]
    return json.dumps(raw_args, separators=(",", ":"), default=str)[:160]


def _clean_text(text: str, limit: int = 140) -> str:
    text = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split()).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def _last_user_summary(raw) -> str:
    """Heuristic: latest user message text (what the session was asked to do)."""
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError, AttributeError):
        return ""
    text = data.get("text")
    if isinstance(text, str) and text.strip():
        return _clean_text(text)
    parts = data.get("content") or []
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, dict):
                t = part.get("text") or part.get("content")
                if isinstance(t, str) and t.strip():
                    return _clean_text(t)
    return ""


def _summary(title: str, active: List[dict], last_user: str) -> str:
    if active:
        tool = active[0]
        name = str(tool.get("name") or "tool")
        detail = _clean_text(tool.get("detail") or "", 120)
        return _clean_text(f"Running {name}: {detail}" if detail else f"Running {name}")
    if last_user and _clean_text(title).lower() != _clean_text(last_user).lower():
        return last_user
    return ""


def _active_tools(raw):
    """Running tool parts from the last assistant message."""
    out = []
    try:
        parts = (json.loads(raw or "{}").get("content") or [])
    except (TypeError, ValueError, AttributeError):
        return out
    for part in reversed(parts):
        state = part.get("state") or {}
        if state.get("status") != "running":
            continue
        name = part.get("name") or "tool"
        out.append({
            "name": name,
            "detail": _detail(state.get("input")),
            "dangerous": name.lower() in _DANGEROUS,
        })
    return out


def _find_transcript_files():
    """Return list of (session_id, cwd, file_path) for recent transcript files."""
    files = []
    if not os.path.exists(CLAUDE_DIR):
        return files
    for project_dir in glob.glob(os.path.join(CLAUDE_DIR, "*")):
        if not os.path.isdir(project_dir):
            continue
        # project_dir name is encoded cwd, decode it
        cwd_encoded = os.path.basename(project_dir)
        # Simple decode: replace - with / and handle special cases
        cwd = cwd_encoded.replace("-", "/")
        if cwd.startswith("/"):
            cwd = cwd[1:]
        cwd = "/" + cwd
        for transcript in glob.glob(os.path.join(project_dir, "*.jsonl")):
            session_id = os.path.basename(transcript).replace(".jsonl", "")
            files.append((session_id, cwd, transcript))
    return files


def _parse_transcript(file_path: str):
    """Parse a JSONL transcript file, return (last_activity, last_message, last_type, tool_calls, last_user_data)."""
    last_activity = 0.0
    last_message = None
    last_type = ""
    tool_calls = ""
    last_user_data = ""
    
    try:
        with open(file_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except (TypeError, ValueError):
                    continue
                
                # Extract timestamp if available
                ts = msg.get("timestamp") or msg.get("time") or msg.get("created_at")
                if isinstance(ts, (int, float)):
                    if ts > 1e12:
                        ts /= 1000.0
                    last_activity = max(last_activity, ts)
                
                role = msg.get("role", "")
                last_type = role
                last_message = msg
                
                if role == "user":
                    last_user_data = json.dumps(msg, separators=(",", ":"), default=str)
                elif role == "assistant":
                    # Check for tool calls
                    content = msg.get("content") or msg.get("tool_calls") or []
                    if isinstance(content, list):
                        has_tools = any(isinstance(c, dict) and c.get("type") in ("tool_use", "tool_call") for c in content)
                        if has_tools:
                            tool_calls = json.dumps(content, separators=(",", ":"), default=str)
    except (OSError, ValueError):
        pass
    
    return last_activity, last_message, last_type, tool_calls, last_user_data


def collect_rows(snap: ProcessSnapshot) -> List[Row]:
    rows: List[Row] = []
    now = time.time()
    
    for session_id, cwd, transcript_path in _find_transcript_files():
        last_activity, last_message, last_type, tool_calls, last_user_data = _parse_transcript(transcript_path)
        
        if last_activity == 0:
            continue
        
        age = max(0.0, now - last_activity)
        if age > _MAX_AGE:
            continue
        
        has_calls = bool(tool_calls)
        if last_type == "user":
            state = State.BUSY
        elif last_type == "assistant" and has_calls:
            # Unanswered tool call after 15s = waiting
            state = State.WAITING if age >= 15 else State.BUSY
        else:
            state = State.IDLE
        
        if state == State.IDLE and age > _STALE_AFTER:
            continue
        
        # Get title from first user message or session_id
        title = session_id[:12]
        try:
            with open(transcript_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except (TypeError, ValueError):
                        continue
                    if msg.get("role") == "user":
                        content = msg.get("content") or msg.get("text") or ""
                        if isinstance(content, list):
                            for part in content:
                                if isinstance(part, dict) and part.get("type") == "text":
                                    text = part.get("text", "")
                                    if text.strip():
                                        title = _clean_text(text, 50)
                                        break
                        elif isinstance(content, str) and content.strip():
                            title = _clean_text(content, 50)
                        break
        except (OSError, ValueError):
            pass
        
        active = _active_tools(tool_calls) if state in (State.BUSY, State.WAITING) else []
        last_user = _last_user_summary(last_user_data)
        
        rows.append(Row(
            key=f"claude:{session_id}",
            agent="claude",
            harness="Claude Code",
            agent_kind="default",
            title=title,
            summary=_summary(title, active, last_user),
            state=state,
            last_activity=last_activity,
            context_tokens=0,  # Not available in transcript
            cwd=cwd,
            wait_since=last_activity if state is State.WAITING else None,
            focus=FocusTarget(
                kind="app",
                value="com.anthropic.claude",
                bundle_id="com.anthropic.claude",
            ),
            source="claude transcript",
            active_tools=active,
            extra={
                "session_id": session_id,
                "role": last_type,
                "last_user_summary": last_user,
            },
        ))
    
    rows.sort(key=lambda r: -r.last_activity)
    return rows[:_MAX_ROWS]