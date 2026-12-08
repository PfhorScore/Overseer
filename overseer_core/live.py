"""Live OpenCode permission requests, question forms, and free-text prompts.

This is the only module allowed to *act* on agent state, and it does so only
through an explicit, user-initiated reply. Rules:

  * No auto-approve. There is no code path that replies without a choice.
  * Re-check the request is still pending immediately before replying.
  * Fail closed: any error returns ok=False and never retries.
  * Every attempt is written to a 0600 append-only local audit log.

Routes verified against the local service's OpenAPI schema on this install:
  * GET  /api/permission/request          — pending permission requests
  * POST /api/session/:sid/permission/:rid/reply — {"reply": once|always|reject}
  * GET  /api/form                        — pending question forms
  * POST /api/session/:sid/form/:fid/reply — {"answer": {key: value, ...}}
  * GET  /api/session?limit=30&order=desc — recent sessions for the chat scan
  * GET  /api/session/:sid/message?limit=3&order=desc — last messages
  * GET  /api/session/:sid                — existence re-check before a prompt
  * POST /api/session/:sid/prompt         — {"text": "..."} (explicit send only)

Auth verified on this install: Basic base64("opencode:<password>") where the
password is the session token in ~/.config/opencode/service.json.
"""

import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .platform import config_dir, ensure_private_dir, ensure_private_file, state_dir

SERVICE_JSON = os.path.expanduser(os.environ.get("OPENCODE_SERVICE_JSON", "~/.config/opencode/service.json"))
_AUDIT_PATH = str(state_dir() / "approvals.jsonl")
_PORT_CACHE = str(state_dir() / "opencode-port")
# Last-seen message per session, so the chat-question scan only re-reads a
# session when its own timestamp moved. No daemon and no extra polling cadence.
_CHAT_CACHE = str(state_dir() / "chat-questions.json")

# Backward-compatible names used by tests/tools.
AUDIT_PATH = _AUDIT_PATH
PORT_CACHE = _PORT_CACHE
CHAT_CACHE = _CHAT_CACHE
_CHAT_MAX_SESSIONS = 12
_CHAT_MAX_CARDS = 5
_CHAT_MAX_AGE_MS = 12 * 3600 * 1000
_CHAT_MAX_TEXT = 2000
CHOICES = ("once", "always", "reject")
_TIMEOUT = 1.5
_CACHE_TTL = 300
_PROJECTS_TTL = 60
# The collector and the approval section both need the same pending list on one
# poll. Share it for two seconds; replies must pass use_cache=False and re-read.
_PENDING_TTL = 2.0
_PENDING_CACHE: List[Any] = [0.0, [], None]
# Mutable holder avoids a `global` declaration; [fetched_at, [directories]].
_PROJECTS_CACHE: List[Any] = [0.0, []]


def _auth_header() -> Optional[str]:
    try:
        with open(SERVICE_JSON, encoding="utf-8") as handle:
            password = json.load(handle)["password"]
    except (OSError, KeyError, ValueError, TypeError):
        return None
    token = base64.b64encode(("opencode:" + password).encode()).decode()
    return "Basic " + token


def _save_ports(ports: List[int]) -> None:
    try:
        ensure_private_dir(Path(PORT_CACHE).parent)
        with open(PORT_CACHE, "w", encoding="utf-8") as handle:
            handle.write(",".join(str(p) for p in ports))
        ensure_private_file(Path(PORT_CACHE))
    except OSError:
        pass


def _ports() -> List[int]:
    """Port of `opencode-cli serve --service`, cached for 5 minutes."""
    try:
        if time.time() - os.path.getmtime(PORT_CACHE) < _CACHE_TTL:
            with open(PORT_CACHE, encoding="utf-8") as handle:
                cached = [int(p) for p in handle.read().split(",") if p]
            if cached:
                return cached
    except (OSError, ValueError):
        pass

    ports: List[int] = []
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "cmdline"]):
            try:
                cmd = " ".join(proc.info.get("cmdline") or [])
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            if "opencode" in cmd and "serve" in cmd and "--service" in cmd:
                try:
                    for conn in proc.net_connections(kind="tcp"):
                        if conn.status == psutil.CONN_LISTEN and conn.laddr.ip in (
                            "127.0.0.1", "::1"
                        ):
                            ports.append(conn.laddr.port)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
    except ImportError:
        pass
    ports = ports or [49374]
    _save_ports(ports)
    return ports


def _request(path: str, method: str = "GET", body: Optional[dict] = None):
    auth = _auth_header()
    if not auth:
        raise RuntimeError("no service token")
    data = json.dumps(body).encode() if body is not None else None
    errors = []
    for port in _ports():
        req = urllib.request.Request(
            "http://127.0.0.1:%d%s" % (port, path),
            data=data,
            method=method,
            headers={"Authorization": auth, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            # 404 on a route means we are talking to a server without this
            # feature; try the next candidate, then fail closed.
            errors.append("HTTP %d" % exc.code)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            errors.append(str(exc))
    raise RuntimeError("; ".join(errors) or "no server")


def _normalize(raw: dict) -> Dict[str, Any]:
    created = raw.get("timeCreated") or raw.get("created") or raw.get("time")
    if isinstance(created, (int, float)) and created > 1e12:
        created /= 1000.0
    age = round(max(0.0, time.time() - float(created))) if created else None
    resources = raw.get("resources") or []
    if not isinstance(resources, list):
        resources = [resources]
    resources = [r if isinstance(r, str) else json.dumps(r, separators=(",", ":"),
                                                        default=str) for r in resources]
    return {
        "id": raw.get("id") or raw.get("requestID") or "",
        "session_id": raw.get("sessionID") or raw.get("sessionId") or "",
        "agent": "opencode",
        "action": raw.get("action") or "tool",
        "resources": resources,
        "description": raw.get("description") or raw.get("source") or "",
        "created": created,
        "age": age,
    }


def _project_dirs() -> List[str]:
    """Known project directories, cached for a minute.

    `/api/permission/request` is scoped to a location. Asking only for the
    service's default directory can miss a request raised by a session in
    another project, so we enumerate the projects once and query each one.
    """
    now = time.time()
    if now - _PROJECTS_CACHE[0] < _PROJECTS_TTL:
        return _PROJECTS_CACHE[1]
    dirs: List[str] = []
    try:
        result = _request("/api/project")
        items = result if isinstance(result, list) else (
            result.get("data", []) if isinstance(result, dict) else [])
        for project in items:
            if not isinstance(project, dict):
                continue
            directory = (project.get("canonical") or project.get("worktree")
                         or project.get("directory"))
            if isinstance(directory, str) and directory and directory not in dirs:
                dirs.append(directory)
    except RuntimeError:
        pass  # project listing is best-effort; the default location still works
    _PROJECTS_CACHE[0] = now
    _PROJECTS_CACHE[1] = dirs
    return dirs


def pending(use_cache: bool = True) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Return (approvals, error), reusing a very short poll-local cache.

    The OpenCode permission endpoint costs ~0.8 s here. The collector and the
    CLI approval section run in the same poll, so a 2 s cache avoids asking
    twice. Actions always call with use_cache=False: a stale re-check would be
    unsafe.
    """
    now = time.time()
    if use_cache and now - _PENDING_CACHE[0] < _PENDING_TTL:
        return _PENDING_CACHE[1], _PENDING_CACHE[2]
    rows, error = _pending_uncached()
    _PENDING_CACHE[:] = [now, rows, error]
    return rows, error


def _pending_uncached() -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Read the live server. Never raises; never writes agent state.

    Queries the default location first, then every known project directory, and
    de-duplicates by (request id, session id). Only the primary error is
    surfaced: a stale project directory must not hide real requests or block a
    reply's re-check.
    """
    paths = ["/api/permission/request"]
    for directory in _project_dirs():
        query = urllib.parse.urlencode({"location[directory]": directory})
        paths.append("/api/permission/request?" + query)

    approvals: List[Dict[str, Any]] = []
    seen = set()
    primary_error: Optional[str] = None
    for index, path in enumerate(paths):
        try:
            result = _request(path)
        except RuntimeError as exc:
            if index == 0:
                primary_error = str(exc)
            continue
        data = result.get("data") if isinstance(result, dict) else None
        if not isinstance(data, list):
            if index == 0:
                primary_error = "unexpected response"
            continue
        for item in data:
            if not isinstance(item, dict):
                continue
            normalized = _normalize(item)
            key = (normalized["id"], normalized["session_id"])
            if key in seen:
                continue
            seen.add(key)
            approvals.append(normalized)

    if not approvals and primary_error:
        return [], primary_error
    return approvals, None


def _audit(record: Dict[str, Any]) -> None:
    try:
        ensure_private_dir(Path(AUDIT_PATH).parent)
        with open(AUDIT_PATH, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")
        ensure_private_file(Path(AUDIT_PATH))
    except OSError:
        pass  # audit failure must not block the action from being reported


def audit_event(kind: str, session_id: str = "", request_id: str = "", **fields: Any) -> Dict[str, Any]:
    """Append a local 0600 audit line for UI-side explicit actions (e.g. blocked focus)."""
    record: Dict[str, Any] = {
        "ok": bool(fields.pop("ok", False)),
        "kind": kind,
        "session_id": session_id,
        "request_id": request_id,
        "error": str(fields.pop("error", "")),
        "at": time.time(),
    }
    record.update(fields)
    _audit(record)
    return record


def reply(session_id: str, request_id: str, choice: str) -> Dict[str, Any]:
    """Explicitly answer ONE pending request. Fail closed on every error."""
    result: Dict[str, Any] = {
        "ok": False, "kind": "permission", "session_id": session_id,
        "request_id": request_id, "choice": choice, "error": "", "at": time.time(),
    }
    if choice not in CHOICES or not session_id or not request_id:
        result["error"] = "invalid arguments"
        _audit(result)
        return result

    # Re-check: the request must still be pending. No stale double-answers.
    try:
        current, err = pending(use_cache=False)
    except Exception as exc:  # defensive: pending() is expected to be safe
        current, err = [], str(exc)
    if err:
        result["error"] = "re-check failed: " + err
        _audit(result)
        return result
    match = next((a for a in current if a["id"] == request_id and
                  a["session_id"] == session_id), None)
    if not match:
        result["error"] = "request no longer pending"
        _audit(result)
        return result
    result["action"] = match["action"]
    result["resources"] = match["resources"]

    path = "/api/session/%s/permission/%s/reply" % (session_id, request_id)
    try:
        _request(path, method="POST", body={"reply": choice})
    except RuntimeError as exc:
        result["error"] = "reply failed: " + exc
        _audit(result)
        return result

    result["ok"] = True
    _audit(result)
    return result


# --- Question forms ---------------------------------------------------------
#
# OpenCode's `question` tool raises a Form: a titled set of fields. The form is
# pending in the service's memory, so the live API is authoritative; the UI
# shows the exact fields and answers one at a time. Nothing here auto-fills a
# default — the user must pick or type a value explicitly.


def _normalize_form(raw: dict) -> Dict[str, Any]:
    fields: List[Dict[str, Any]] = []
    for field in raw.get("fields") or []:
        if not isinstance(field, dict):
            continue
        options = []
        for option in field.get("options") or []:
            if isinstance(option, dict) and option.get("value") is not None:
                options.append({
                    "value": str(option["value"]),
                    "label": str(option.get("label") or option["value"]),
                })
        fields.append({
            "key": str(field.get("key") or ""),
            "title": str(field.get("title") or field.get("key") or "Answer"),
            "detail": str(field.get("description") or ""),
            "type": str(field.get("type") or "string"),
            "options": options[:8],
            "multi": field.get("type") == "multiselect",
            "required": bool(field.get("required")),
        })
    return {
        "id": raw.get("id") or "",
        "session_id": raw.get("sessionID") or raw.get("sessionId") or "",
        "agent": "opencode",
        "kind": "form",
        "action": str(raw.get("title") or "Question"),
        "resources": [],
        "description": "OpenCode is waiting for an answer",
        "fields": fields[:6],
        "created": None,
        "age": None,
    }


def pending_forms() -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Return (forms, error). Never raises; never writes agent state."""
    try:
        result = _request("/api/form")
    except RuntimeError as exc:
        return [], str(exc)
    data = result.get("data") if isinstance(result, dict) else result
    if not isinstance(data, list):
        return [], "unexpected form response"
    forms = []
    for item in data:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        form = _normalize_form(item)
        # Only forms we can actually render are worth offering.
        if form["fields"]:
            forms.append(form)
    return forms, None


def answer_form(session_id: str, form_id: str, answer: Dict[str, Any]) -> Dict[str, Any]:
    """Explicitly answer ONE pending form. Re-checks; fails closed; audits."""
    result: Dict[str, Any] = {
        "ok": False, "kind": "form", "session_id": session_id,
        "request_id": form_id, "answer": answer, "error": "", "at": time.time(),
    }
    if not session_id or not form_id or not isinstance(answer, dict) or not answer:
        result["error"] = "invalid arguments"
        _audit(result)
        return result

    try:
        current, err = pending_forms()
    except Exception as exc:  # defensive: pending_forms() is expected to be safe
        current, err = [], str(exc)
    if err:
        result["error"] = "re-check failed: " + err
        _audit(result)
        return result
    match = next((f for f in current if f["id"] == form_id and
                  f["session_id"] == session_id), None)
    if not match:
        result["error"] = "form no longer pending"
        _audit(result)
        return result

    # Accept only keys the form actually declared. This keeps a stale or
    # hand-edited answer from smuggling in an arbitrary field.
    allowed = {f["key"] for f in match["fields"] if f["key"]}
    cleaned = {str(k): v for k, v in answer.items() if k in allowed}
    if not cleaned:
        result["error"] = "no matching form fields"
        _audit(result)
        return result
    result["answer"] = cleaned

    path = "/api/session/%s/form/%s/reply" % (session_id, form_id)
    try:
        _request(path, method="POST", body={"answer": cleaned})
    except RuntimeError as exc:
        result["error"] = "form reply failed: " + exc
        _audit(result)
        return result

    result["ok"] = True
    _audit(result)
    return result


# --- Chat questions ---------------------------------------------------------
#
# A plain chat question has no pending API state: it is only the last assistant
# text part. This adapter is therefore deliberately conservative and labelled
# as a heuristic in the UI. It never guesses multiple-choice buttons from prose
# and never sends a reply until the user explicitly asks for one.


def _chat_cache_load() -> Dict[str, Any]:
    try:
        with open(CHAT_CACHE, encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            if not isinstance(data.get("answered"), list):
                data["answered"] = []
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"version": 1, "sessions": {}, "answered": []}


def _chat_cache_save(cache: Dict[str, Any]) -> None:
    try:
        ensure_private_dir(Path(CHAT_CACHE).parent)
        with open(CHAT_CACHE, "w", encoding="utf-8") as handle:
            json.dump(cache, handle, separators=(",", ":"))
        ensure_private_file(Path(CHAT_CACHE))
    except (OSError, TypeError, ValueError):
        pass  # a cache miss only costs one extra read on the next poll


def _chat_mark_answered(session_id: str, message_id: str) -> None:
    """Suppress a just-answered message even if an old transcript resurfaces."""
    cache = _chat_cache_load()
    answered = cache["answered"]
    if message_id not in answered:
        answered.append(message_id)
    del answered[:-100]  # bounded; the transcript itself is the long-term record
    entry = cache["sessions"].get(session_id)
    if isinstance(entry, dict):
        entry["question"] = None
    _chat_cache_save(cache)


def _chat_candidate(messages: Any, now_ms: float) -> Optional[Dict[str, Any]]:
    """Return a conservative question candidate from the newest message, or None."""
    if not isinstance(messages, list) or not messages:
        return None
    message = messages[0]
    if not isinstance(message, dict) or message.get("type") != "assistant":
        return None
    parts = message.get("content") or []
    if not isinstance(parts, list):
        return None

    texts: List[str] = []
    last_visible: Optional[str] = None
    for part in parts:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind == "reasoning":
            continue
        last_visible = kind
        # The structured question tool has its own authoritative form card.
        if kind == "tool" and part.get("name") == "question":
            return None
        if kind == "text" and part.get("text"):
            texts.append(str(part["text"]))

    # Only a completed assistant turn whose last visible part is plain text can
    # be a chat question. A tool call after the text means the agent continued.
    if last_visible != "text" or not texts:
        return None
    text = texts[-1].strip()
    if not text or not text.endswith("?") or len(text) > _CHAT_MAX_TEXT:
        return None
    if "User has answered your questions" in text:
        return None
    metadata = message.get("metadata") or {}
    if isinstance(metadata, dict) and metadata.get("answers"):
        return None

    timing = message.get("time") or {}
    completed = timing.get("completed") if isinstance(timing, dict) else None
    if not isinstance(completed, (int, float)):
        return None
    if completed > now_ms + 60_000 or now_ms - completed > _CHAT_MAX_AGE_MS:
        return None
    message_id = message.get("id")
    if not isinstance(message_id, str) or not message_id:
        return None
    return {"id": message_id, "text": text, "created": completed / 1000.0}


def _chat_card(row: Dict[str, Any], question: Dict[str, Any]) -> Dict[str, Any]:
    created = float(question["created"])
    return {
        "id": question["id"],
        "session_id": str(row.get("id") or ""),
        "agent": "opencode",
        "kind": "chat",
        "action": "Chat question",
        "resources": [str(row.get("title") or "OpenCode session")],
        "description": question["text"],
        "created": created,
        "age": max(0, round(time.time() - created)),
    }


def pending_chat_questions(strict: bool = False) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Return (heuristic cards, error). Never raises; never writes agent state.

    `strict` is used by the reply path: a failed message re-check must fail
    closed instead of trusting a cached question that may already be answered.
    """
    cache = _chat_cache_load()
    entries = cache["sessions"]
    answered_ids = {str(item) for item in cache["answered"] if isinstance(item, str)}
    now_ms = time.time() * 1000
    try:
        result = _request("/api/session?limit=30&order=desc")
    except RuntimeError as exc:
        return [], str(exc)
    rows = result.get("data") if isinstance(result, dict) else result
    if not isinstance(rows, list):
        return [], "unexpected session response"

    cards: List[Dict[str, Any]] = []
    changed = False
    live_sessions = set()
    for row in rows[:_CHAT_MAX_SESSIONS]:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        sid = str(row["id"])
        live_sessions.add(sid)
        timing = row.get("time") or {}
        updated = timing.get("updated") if isinstance(timing, dict) else None
        if not isinstance(updated, (int, float)) or now_ms - updated > _CHAT_MAX_AGE_MS:
            if sid in entries:
                entries.pop(sid, None)
                changed = True
            continue

        cached = entries.get(sid)
        question = cached.get("question") if isinstance(cached, dict) else None
        if question and question.get("id") in answered_ids:
            question = None
            if isinstance(cached, dict):
                cached["question"] = None
                changed = True
        if not (isinstance(cached, dict) and cached.get("updated") == updated):
            try:
                messages = _request("/api/session/%s/message?limit=3&order=desc" % sid)
            except RuntimeError as exc:
                if strict:
                    return [], "message re-check failed: " + str(exc)
                continue  # keep the last known card; the next poll will retry
            data = messages.get("data") if isinstance(messages, dict) else messages
            question = _chat_candidate(data, now_ms)
            if question and question["id"] in answered_ids:
                question = None
            entries[sid] = {"updated": updated, "question": question}
            changed = True
        if question:
            cards.append(_chat_card(row, question))

    for sid in list(entries):
        if sid not in live_sessions:
            entries.pop(sid, None)
            changed = True
    if changed:
        _chat_cache_save(cache)
    cards.sort(key=lambda card: card.get("created") or 0, reverse=True)
    return cards[:_CHAT_MAX_CARDS], None


def answer_chat(session_id: str, message_id: str, text: str) -> Dict[str, Any]:
    """Explicitly reply to one heuristic chat question. Audited, fail closed."""
    result: Dict[str, Any] = {
        "ok": False, "kind": "chat", "session_id": session_id,
        "request_id": message_id, "text": text[:400], "error": "", "at": time.time(),
    }
    cleaned = (text or "").strip()
    if not session_id or not message_id or not cleaned or len(cleaned) > _CHAT_MAX_TEXT:
        result["error"] = "invalid chat reply"
        _audit(result)
        return result
    result["text"] = cleaned

    try:
        current, err = pending_chat_questions(strict=True)
    except Exception as exc:  # defensive: pending_chat_questions() is expected to be safe
        current, err = [], str(exc)
    if err:
        result["error"] = "re-check failed: " + err
        _audit(result)
        return result
    match = next((card for card in current if card["id"] == message_id and
                  card["session_id"] == session_id), None)
    if not match:
        result["error"] = "question no longer pending"
        _audit(result)
        return result
    result["description"] = match["description"]

    try:
        _request("/api/session/%s/prompt" % session_id,
                 method="POST", body={"text": cleaned})
    except RuntimeError as exc:
        result["error"] = "chat reply failed: " + exc
        _audit(result)
        return result

    _chat_mark_answered(session_id, message_id)
    result["ok"] = True
    _audit(result)
    return result


# --- Free-text prompts ------------------------------------------------------
#
# Sending text resumes/steers a session. It is a real mutation, so the CLI
# requires an explicit --prompt flag and this function verifies the session
# still exists immediately before sending. There is no "pending" state to
# re-check for free text; the existence check is the equivalent guard.


def prompt(session_id: str, text: str) -> Dict[str, Any]:
    """Explicitly send one short message into a session. Audited, fail closed."""
    result: Dict[str, Any] = {
        "ok": False, "kind": "prompt", "session_id": session_id,
        "text": text[:400], "error": "", "at": time.time(),
    }
    cleaned = (text or "").strip()
    if not session_id or not cleaned or len(cleaned) > 2000:
        result["error"] = "invalid prompt"
        _audit(result)
        return result
    result["text"] = cleaned

    try:
        session = _request("/api/session/%s" % session_id)
    except RuntimeError as exc:
        result["error"] = "session re-check failed: " + exc
        _audit(result)
        return result
    if not isinstance(session, dict) or not session.get("id"):
        result["error"] = "session no longer exists"
        _audit(result)
        return result

    try:
        _request("/api/session/%s/prompt" % session_id,
                 method="POST", body={"text": cleaned})
    except RuntimeError as exc:
        result["error"] = "prompt failed: " + exc
        _audit(result)
        return result

    result["ok"] = True
    _audit(result)
    return result
