"""Hermes sessions from local state DBs. Read-only, indexed, bounded.

Verified on this Mac: main DB ~549 MB in WAL mode; the query below uses
idx_sessions_effective_activity + idx_messages_session and takes ~17 ms.
"""

import glob
import json
import os
import sqlite3
import time
import urllib.parse
from typing import List

from ..model import FocusTarget, Row, State
from ..proc import ProcessSnapshot
from ..sql import read_only

HERMES_DIR = os.path.expanduser("~/.hermes")

# Human-facing sources only. Mirrors Hermes' own INTERNAL_LISTING_SOURCES plus
# internal chat types that must never appear in a user-facing list.
_EXCLUDED_SOURCES = (
    "kanban", "tool", "oneshot", "subagent", "cron", "bot_room", "room_plumbing"
)

# Desktop sessions are closed in SQLite when their websocket drops, so `ended_at`
# is not a liveness signal here. Recency is. Idle sessions older than
# `_STALE_AFTER` are noise; a role-based busy/waiting state can also go stale,
# so nothing older than `_HARD_MAX` is shown at all.
_STALE_AFTER = 4 * 3600
_HARD_MAX = 24 * 3600
_MAX_ROWS = 12

_QUERY = """
WITH recent AS (
  SELECT id, title, display_name, session_key,
         COALESCE(cwd, git_repo_root) AS path,
         COALESCE(profile_name, 'default') AS profile,
         COALESCE(last_activity_at, started_at) AS activity_at,
         model_config
  FROM sessions
  WHERE hidden = 0 AND archived = 0
    AND source NOT IN (%s)
    AND (title IS NULL OR title <> 'Bot Chat')
  ORDER BY activity_at DESC
  LIMIT 20
)
SELECT r.id, r.title, r.display_name, r.session_key, r.path, r.profile,
       r.activity_at, r.model_config,
       lm.timestamp, lm.role, lm.tool_calls, lm.finish_reason,
       (SELECT um.content FROM messages um
          WHERE um.session_id = r.id AND um.role = 'user' AND (um.active = 1 OR um.compacted = 1)
          ORDER BY um.timestamp DESC, um.id DESC LIMIT 1) AS last_user_content
FROM recent r
LEFT JOIN messages lm ON lm.id = (
  SELECT m.id FROM messages m
  WHERE m.session_id = r.id AND (m.active = 1 OR m.compacted = 1)
  ORDER BY m.timestamp DESC, m.id DESC
  LIMIT 1
)
ORDER BY r.activity_at DESC
""" % ", ".join("?" for _ in _EXCLUDED_SOURCES)


def _context(model_config):
    try:
        anchor = json.loads(model_config or "{}").get("_usage_anchor") or {}
        return int(anchor.get("prompt_tokens") or 0) + int(anchor.get("completion_tokens") or 0)
    except (TypeError, ValueError, AttributeError):
        return 0


_DANGEROUS = {
    "terminal", "shell", "bash", "write_file", "edit_file", "write", "edit",
    "patch", "delete", "remove", "browser", "fetch", "delegate_task", "task",
}


def _detail(raw_args):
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


def _summary(title: str, active: List[dict], last_user: str) -> str:
    if active:
        tool = active[0]
        name = str(tool.get("name") or "tool")
        detail = _clean_text(tool.get("detail") or "", 120)
        return _clean_text(f"Running {name}: {detail}" if detail else f"Running {name}")
    last_user = _clean_text(last_user)
    if last_user and _clean_text(title).lower() != last_user.lower():
        return last_user
    return ""


def _active_tools(raw, in_flight):
    """Most recent tool call when this session is doing work."""
    if not in_flight:
        return []
    try:
        calls = json.loads(raw or "[]")
    except (TypeError, ValueError, AttributeError):
        return []
    if not isinstance(calls, list):
        return []
    out = []
    for call in reversed(calls):
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        name = fn.get("name") or call.get("name") or "tool"
        out.append({
            "name": name,
            "detail": _detail(fn.get("arguments")),
            "dangerous": name.lower() in _DANGEROUS,
        })
    return out[:3]


def _db_paths():
    return [os.path.join(HERMES_DIR, "state.db")] + sorted(
        glob.glob(os.path.join(HERMES_DIR, "profiles", "*", "state.db"))
    )


def collect_rows(snap: ProcessSnapshot) -> List[Row]:
    rows: List[Row] = []
    for db in _db_paths():
        if not os.path.exists(db):
            continue
        profile_from_path = "default"
        marker = "/profiles/"
        if marker in db:
            profile_from_path = db.split(marker, 1)[1].split("/", 1)[0]
        try:
            with read_only(db, timeout=1.0) as con:
                found = con.execute(_QUERY, _EXCLUDED_SOURCES).fetchall()
        except sqlite3.Error:
            continue

        for (sid, title, display_name, skey, path, profile, activity, model_config,
             last_ts, role, tool_calls, finish_reason, last_user_content) in found:
            if not sid:
                continue
            last = last_ts or activity or time.time()
            age = max(0.0, time.time() - last)
            if age > _HARD_MAX:
                continue
            has_calls = bool(tool_calls)
            if role in ("user", "tool"):
                state = State.BUSY
            elif role == "assistant" and has_calls:
                # Upstream heuristic: unanswered tool call after 15 s, with no
                # child process to prove a tool is still running.
                state = State.WAITING if age >= 15 else State.BUSY
            else:
                state = State.IDLE

            if state == State.IDLE and age > _STALE_AFTER:
                continue

            label = title or display_name or skey or sid[:12]
            active = _active_tools(tool_calls, state in (State.BUSY, State.WAITING))
            last_user = _clean_text(last_user_content or "")
            rows.append(Row(
                key="hermes:%s:%s" % (profile_from_path, sid),
                agent="hermes",
                harness="Hermes",
                agent_kind=profile or profile_from_path,
                title=label,
                summary=_summary(label, active, last_user),
                state=state,
                last_activity=last,
                context_tokens=_context(model_config),
                cwd=path or "",
                wait_since=last if state is State.WAITING else None,
                focus=FocusTarget(
                    kind="url",
                    value="hermes://open/" + urllib.parse.quote(sid, safe=""),
                ),
                source="%s · %s" % (profile or profile_from_path, os.path.basename(db)),
                active_tools=active,
                extra={"session_id": sid, "role": role or "", "last_user_summary": last_user},
            ))
    rows.sort(key=lambda r: -r.last_activity)
    return rows[:_MAX_ROWS]
