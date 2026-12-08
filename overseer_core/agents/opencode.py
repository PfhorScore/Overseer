"""OpenCode sessions from the local opencode.db. Read-only, bounded.

Authoritative approval state lives in the running server's memory, not SQLite.
When live approval data is available, we use it; if the live check fails, we
fall back to the old conservative heuristic and label it as such.
"""

import json
import os
import sqlite3
import time
from typing import List

from ..model import FocusTarget, Row, State
from ..proc import ProcessSnapshot
from ..sql import read_only
try:
    from .. import live as _live
except Exception:  # optional live approval source
    _live = None

DB = os.path.expanduser("~/.local/share/opencode/opencode.db")
BUNDLE_ID = "ai.opencode.desktop"
# Hard ceiling: no session older than this is shown, even if a heuristic still
# says busy. The query window and age check both use this.
_MAX_AGE_MS = 24 * 3600 * 1000
# Inside that ceiling, an idle session with no new message in this long is
# stale for the main view. Busy/waiting sessions are kept until the hard ceiling.
_STALE_AFTER = 8 * 3600
_MAX_ROWS = 12
# Keep the nested list short. The panel collapses it by default anyway.
_MAX_CHILDREN = 6

# Tool names worth surfacing as potentially dangerous work in flight.
_DANGEROUS = {
    "shell", "bash", "write", "edit", "patch", "apply_patch", "delete",
    "remove", "mv", "cp", "browser", "fetch", "webfetch", "task", "delegate",
}

_QUERY = """
WITH recent AS (
  SELECT session_id, MAX(time_created) AS last_msg_ts
  FROM session_message
  WHERE time_created >= ?
  GROUP BY session_id
  ORDER BY last_msg_ts DESC
  LIMIT 40
)
SELECT r.session_id AS id, s.title, s.directory, s.parent_id, s.path,
       MAX(s.time_updated, r.last_msg_ts) AS last_activity,
       (SELECT m.type FROM session_message m
          WHERE m.session_id = r.session_id ORDER BY m.seq DESC LIMIT 1) AS last_type,
       (SELECT m.data FROM session_message m
          WHERE m.session_id = r.session_id ORDER BY m.seq DESC LIMIT 1) AS last_data,
       (SELECT m.time_created FROM session_message m
          WHERE m.session_id = r.session_id ORDER BY m.seq DESC LIMIT 1) AS last_msg_time,
       (SELECT m.data FROM session_message m
          WHERE m.session_id = r.session_id AND m.type = 'user' ORDER BY m.seq DESC LIMIT 1) AS last_user_data,
       s.time_busy, s.time_idle, s.time_suspended, s.idle_outcome,
       s.tokens_input, s.tokens_output, s.tokens_reasoning,
       s.tokens_cache_read, s.tokens_cache_write,
       COALESCE(s.agent, 'build') AS agent_kind, s.permission
FROM recent r
JOIN session_v2 s ON s.id = r.session_id
ORDER BY last_activity DESC
LIMIT 40
"""

# Child sessions come from the same indexed recent-message window. Results are
# grouped by parent_id in _child_sessions() and attached to the parent's row;
# a child never appears as a top-level row of its own.
_CHILD_QUERY = """
WITH recent AS (
  SELECT m.session_id, MAX(m.time_created) AS last_msg_ts
  FROM session_message m
  WHERE m.time_created >= ?
  GROUP BY m.session_id
  ORDER BY last_msg_ts DESC
  LIMIT 100
)
SELECT r.session_id AS id, s.parent_id, s.title,
       COALESCE(s.agent, 'agent') AS agent_kind,
       MAX(s.time_updated, r.last_msg_ts) AS last_activity,
       r.last_msg_ts AS last_msg_time,
       (SELECT m2.data FROM session_message m2
          WHERE m2.session_id = r.session_id ORDER BY m2.seq DESC LIMIT 1) AS last_data,
       s.time_busy, s.time_idle
FROM recent r
JOIN session_v2 s ON s.id = r.session_id
WHERE s.parent_id IS NOT NULL
ORDER BY last_activity DESC
LIMIT 100
"""


def _detail(raw_input):
    """One short human-readable line from a tool's input object."""
    if not isinstance(raw_input, dict):
        return ""
    for key in ("command", "cmd", "path", "file_path", "filename", "url", "query", "prompt", "description"):
        value = raw_input.get(key)
        if value:
            return str(value).replace("\n", " ").strip()[:160]
    if raw_input:
        return json.dumps(raw_input, separators=(",", ":"), default=str)[:160]
    return ""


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
    # OpenCode stores user text in data.text and/or content parts.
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


def _summary(title: str, active: List[dict], last_user: str, approved: List[str]) -> str:
    if active:
        tool = active[0]
        name = str(tool.get("name") or "tool")
        detail = _clean_text(tool.get("detail") or "", 120)
        return _clean_text(f"Running {name}: {detail}" if detail else f"Running {name}")
    if last_user and _clean_text(title).lower() != _clean_text(last_user).lower():
        return last_user
    if approved:
        return _clean_text("Approved: " + ", ".join(approved[:3]))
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


def _approved_actions(raw):
    """Saved 'always allow' rules from session_v2.permission."""
    try:
        rules = json.loads(raw or "[]")
    except (TypeError, ValueError, AttributeError):
        return []
    if not isinstance(rules, list):
        return []
    return sorted({r["action"] for r in rules
                   if isinstance(r, dict) and r.get("effect") == "allow"
                   and r.get("action")})


def _child_sessions(con, now_ms: int):
    """Group recent child sessions by parent id.

    Returns {parent_session_id: [compact child dicts, newest first]}. The
    parent/child link is authoritative in OpenCode's session_v2.parent_id; the
    state of each child is the same labelled heuristic used for root rows.
    """
    groups = {}
    try:
        found = con.execute(_CHILD_QUERY, (now_ms - _MAX_AGE_MS,)).fetchall()
    except sqlite3.Error:
        return groups
    for (sid, parent_id, title, agent_kind, last_activity, last_msg_time,
         last_data, time_busy, time_idle) in found:
        if not sid or not parent_id:
            continue
        # Message time is real activity; session.updated can be touched by a
        # view or metadata write and would make a stale child look fresh.
        last = (last_msg_time or last_activity or now_ms) / 1000.0
        tools = _active_tools(last_data) if (time_busy or 0) > (time_idle or 0) else []
        if tools and time.time() - last >= 10:
            state = "waiting"
        elif tools or (time_busy or 0) > (time_idle or 0):
            state = "busy"
        else:
            state = "idle"
        if state == "idle" and time.time() - last > _STALE_AFTER:
            continue
        groups.setdefault(parent_id, []).append({
            "key": "opencode:child:" + sid,
            "session_id": sid,
            "title": title or agent_kind or sid[:12],
            "agent_kind": agent_kind or "agent",
            "state": state,
            "last_activity": last,
            "age": max(0, round(time.time() - last)),
            "active_tool": tools[0]["name"] if tools else "",
            "focus": {"kind": "app", "value": BUNDLE_ID, "bundle_id": BUNDLE_ID},
        })
    for children in groups.values():
        children.sort(key=lambda c: -c["last_activity"])
        del children[_MAX_CHILDREN:]
    return groups


def collect_rows(snap: ProcessSnapshot) -> List[Row]:
    if not os.path.exists(DB):
        return []
    now_ms = int(time.time() * 1000)
    pending_session_ids = None
    if _live is not None:
        try:
            approvals, _err = _live.pending()
            pending_session_ids = {
                str(a.get("session_id") or "")
                for a in approvals or []
                if isinstance(a, dict) and a.get("session_id")
            }
        except Exception:
            pending_session_ids = None
    try:
        with read_only(DB, timeout=1.0) as con:
            found = con.execute(_QUERY, (now_ms - _MAX_AGE_MS,)).fetchall()
            children_by_parent = _child_sessions(con, now_ms)
    except sqlite3.Error:
        return []

    rows: List[Row] = []
    for rec in found:
        (sid, title, directory, parent_id, path, last_activity, last_type,
         last_data, last_msg_time, last_user_data, time_busy, time_idle, time_suspended,
         idle_outcome, tin, tout, treason, tread, twrite,
         agent_kind, permission) = rec
        if not sid or parent_id or path == "workspace" or not title:
            continue
        # Helper/ACP sessions live in temp dirs with no visible title.
        if directory and ("/private/var/folders/" in directory or "/.hermes/runtime/" in directory):
            continue
        # `time_updated` is not activity: opening or touching a session bumps
        # it. Use the newest message so an old conversation cannot masquerade
        # as fresh, falling back to session time only for a message-less session.
        last = (last_msg_time or last_activity or now_ms) / 1000.0
        age = max(0.0, time.time() - last)
        if age > _MAX_AGE_MS / 1000.0:
            continue

        busy = (time_busy or 0) > (time_idle or 0)
        active = _active_tools(last_data) if busy else []
        pending_approval = sid in pending_session_ids if pending_session_ids is not None else False
        if pending_session_ids is None:
            # Live approval check unavailable: conservative fallback.
            waiting = bool(active) and age >= 10
            heuristic = True
        else:
            # Live approval data is authoritative for "waiting for you".
            # A running tool without a pending approval is active work, not waiting.
            waiting = pending_approval
            heuristic = False
        if waiting:
            state = State.WAITING
        elif busy or (bool(active) and not pending_approval):
            state = State.BUSY
        else:
            state = State.IDLE

        # Main view is triage, not a session browser. Keep active work no
        # matter how long it has run, but drop conversations nobody has touched
        # in 8 hours. They remain in the agent's own UI.
        if state == State.IDLE and age > _STALE_AFTER:
            continue

        ctx = sum(int(x or 0) for x in (tin, tout, treason, tread, twrite))
        approved = _approved_actions(permission)
        last_user = _last_user_summary(last_user_data)
        rows.append(Row(
            key="opencode:%s" % sid,
            agent="opencode",
            harness="OpenCode",
            agent_kind=agent_kind or "build",
            title=title,
            summary=_summary(title, active, last_user, approved),
            state=state,
            last_activity=last,
            context_tokens=ctx,
            cwd=directory or "",
            wait_since=last if waiting else None,
            focus=FocusTarget(kind="app", value=BUNDLE_ID, bundle_id=BUNDLE_ID),
            source="opencode.db",
            active_tools=active,
            approved_actions=approved,
            extra={
                "session_id": sid,
                "heuristic": heuristic,
                "running_tool": active[0]["name"] if active else "",
                "last_type": last_type or "",
                "pending_approval": pending_approval,
                "approval_source": "live" if pending_session_ids is not None else "heuristic",
                "last_user_summary": last_user,
            },
        ))
    # Attach children to their parent. Root rows are the only ones collected,
    # so a child whose parent is outside the displayed window is simply dropped
    # rather than shown without context.
    for row in rows:
        children = children_by_parent.get(row.extra.get("session_id", ""), [])
        row.subagents = children
        if children:
            row.extra["subagent_count"] = len(children)

    rows.sort(key=lambda r: -r.last_activity)
    return rows[:_MAX_ROWS]
