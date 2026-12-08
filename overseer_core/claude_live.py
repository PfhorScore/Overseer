"""Live Claude Code approvals via PermissionRequest HTTP hook.

Claude Code POSTs PermissionRequest to our HTTP endpoint and expects a JSON
response with {"behavior": "allow"|"deny", "updatedInput": {...}} in the
SAME HTTP response. We implement long-polling: hold the request until the
user decides via the menu bar, then return the decision.
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Dict, List, Optional, Tuple

from . import live
from .platform import state_dir

CLAUDE_HOME = os.path.expanduser(os.environ.get("CLAUDE_HOME", "~/.claude"))
_DEADLINE = 1.0
_MAX_REQUESTS = 16
_HOOK_TIMEOUT = 10.0  # seconds to wait for user decision

# Pending requests waiting for user decision
_PENDING: List[Dict[str, Any]] = []
_PENDING_LOCK = threading.Lock()
# Condition variables for each waiting request
_WAITERS: Dict[str, threading.Condition] = {}
_SERVER: Optional[HTTPServer] = None
_PORT: Optional[int] = None


def _audit(rec: Dict[str, Any]):
    live._audit({"agent": "claude", **rec})


def _server_path() -> str:
    """Path to store the active hook port for the collector to read."""
    return str(state_dir() / "claude_hook_port.txt")


def _write_port(port: int):
    os.makedirs(state_dir(), exist_ok=True)
    with open(_server_path(), "w") as f:
        f.write(str(port))
    os.chmod(_server_path(), 0o600)


def _read_port() -> Optional[int]:
    try:
        with open(_server_path()) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def _clear_port():
    try:
        os.unlink(_server_path())
    except OSError:
        pass


def _remove_pending(request_id: str) -> Optional[Dict[str, Any]]:
    """Remove and return a pending request by ID."""
    with _PENDING_LOCK:
        for i, req in enumerate(_PENDING):
            if req["request_id"] == request_id:
                return _PENDING.pop(i)
    return None


class _HookHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/permission":
            self.send_response(404)
            self.end_headers()
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            data = json.loads(body)
        except (OSError, ValueError, UnicodeDecodeError):
            self._send_json(400, {"ok": False, "error": "invalid request"})
            return

        session_id = str(data.get("session_id") or "")
        request_id = str(data.get("request_id") or "")
        tool = str(data.get("tool") or "")
        input_data = data.get("input") or {}
        description = str(data.get("description") or "")
        allow_permanent = bool(data.get("allow_permanent", False))

        if not (session_id and request_id and tool):
            self._send_json(400, {"ok": False, "error": "missing fields"})
            return

        # Check if we already have a cached decision for this request
        with _PENDING_LOCK:
            cached = None
            for req in _PENDING:
                if req["request_id"] == request_id and req.get("decision") is not None:
                    cached = req["decision"]
                    break
            if cached:
                # Return cached decision
                _audit({
                    "ok": True, "kind": "permission", "session_id": session_id,
                    "request_id": request_id, "tool": tool,
                    "decision": cached, "cached": True, "at": time.time(),
                })
                self._send_json(200, cached)
                return

        # No cached decision - store the request and wait for user
        condition = threading.Condition()
        with _PENDING_LOCK:
            # Dedup by request_id
            if any(p["request_id"] == request_id for p in _PENDING):
                # Already waiting - use existing condition
                for req in _PENDING:
                    if req["request_id"] == request_id:
                        condition = req["condition"]
                        break
            else:
                if len(_PENDING) >= _MAX_REQUESTS:
                    _PENDING.pop(0)
                _PENDING.append({
                    "session_id": session_id,
                    "request_id": request_id,
                    "tool": tool,
                    "input": input_data,
                    "description": description,
                    "allow_permanent": allow_permanent,
                    "created": time.time(),
                    "condition": condition,
                    "decision": None,
                })
                _WAITERS[request_id] = condition

        # Wait for decision with timeout
        got_decision = False
        decision = None
        with condition:
            got_decision = condition.wait(timeout=_HOOK_TIMEOUT)
            if got_decision:
                # Find the decision
                for req in _PENDING:
                    if req["request_id"] == request_id:
                        decision = req.get("decision")
                        break

        if decision:
            _audit({
                "ok": True, "kind": "permission", "session_id": session_id,
                "request_id": request_id, "tool": tool,
                "decision": decision, "cached": False, "at": time.time(),
            })
            self._send_json(200, decision)
        else:
            # Timeout - default deny
            default_decision = {"behavior": "deny"}
            _audit({
                "ok": True, "kind": "permission", "session_id": session_id,
                "request_id": request_id, "tool": tool,
                "decision": default_decision, "timeout": True, "at": time.time(),
            })
            self._send_json(200, default_decision)

        # Clean up
        _remove_pending(request_id)
        _WAITERS.pop(request_id, None)

    def _send_json(self, status: int, data: Dict[str, Any]):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data, separators=(",", ":")).encode("utf-8"))

    def log_message(self, format, *args):
        pass


def _start_server() -> bool:
    """Start the HTTP hook server on a random port. Returns True on success."""
    global _SERVER, _PORT
    if _SERVER is not None:
        return True
    try:
        _SERVER = HTTPServer(("127.0.0.1", 0), _HookHandler)
        _PORT = _SERVER.server_port
        _write_port(_PORT)
        thread = threading.Thread(target=_SERVER.serve_forever, daemon=True)
        thread.start()
        return True
    except OSError:
        _SERVER = None
        _PORT = None
        return False


def _stop_server():
    global _SERVER, _PORT
    if _SERVER is not None:
        _SERVER.shutdown()
        _SERVER.server_close()
        _SERVER = None
        _PORT = None
        _clear_port()


def ensure_hook_registered() -> Tuple[bool, str]:
    """Ensure the hook is registered in Claude's settings.json. Returns (ok, error)."""
    settings_path = os.path.join(CLAUDE_HOME, "settings.json")
    try:
        if os.path.exists(settings_path):
            with open(settings_path, encoding="utf-8") as f:
                settings = json.load(f)
        else:
            settings = {}
    except (OSError, ValueError):
        settings = {}

    hooks = settings.setdefault("hooks", {})
    perm_hooks = hooks.setdefault("PermissionRequest", [])

    # Ensure server is running
    if not _start_server():
        return False, "failed to start hook server"
    port = _read_port()
    if not port:
        return False, "hook port not available"

    hook_url = f"http://127.0.0.1:{port}/permission"
    matcher = ".*"  # match all tools

    # Remove any existing entries that point to localhost permission hooks (stale ports)
    filtered = []
    for entry in perm_hooks:
        existing_hooks = entry.get("hooks", [])
        has_local_hook = any(
            isinstance(h.get("command"), str) and h["command"].startswith("http://127.0.0.1:") and "/permission" in h["command"]
            for h in existing_hooks
        )
        if not has_local_hook:
            filtered.append(entry)
    perm_hooks[:] = filtered

    # Add our hook entry
    perm_hooks.append({
        "matcher": matcher,
        "hooks": [{"type": "command", "command": hook_url, "timeout": 15}],
    })

    try:
        os.makedirs(CLAUDE_HOME, exist_ok=True)
        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
        os.chmod(settings_path, 0o600)
        return True, ""
    except OSError as exc:
        return False, str(exc)


def pending() -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Return (requests, error). Never raises; never writes Claude state."""
    # Auto-start server and register hook on first call
    if _SERVER is None:
        ok, err = ensure_hook_registered()
        if not ok:
            return [], err

    with _PENDING_LOCK:
        now = time.time()
        out = []
        for req in _PENDING[:_MAX_REQUESTS]:
            tool = req["tool"]
            input_data = req["input"]
            description = req["description"]
            allow_permanent = req["allow_permanent"]

            # Build detail string
            detail_parts = [tool]
            for key in ("command", "cmd", "path", "file_path", "filename", "url", "query", "prompt"):
                if input_data.get(key):
                    detail_parts.append(str(input_data[key]))
            detail = " ".join(detail_parts)[:200]

            out.append({
                "id": req["request_id"],
                "session_id": f"claude:{req['session_id']}",
                "agent": "claude",
                "kind": "permission",
                "action": tool,
                "resources": [detail] if detail else [tool],
                "description": description or f"Claude wants to run {tool}",
                "choices": ["once", "always", "deny"],
                "allow_permanent": allow_permanent,
                "fields": [],
                "created": req["created"],
                "age": round(now - req["created"]),
            })
        return out, None


def reply(session_id: str, request_id: str, choice: str) -> Dict[str, Any]:
    """Explicitly answer ONE Claude PermissionRequest. Re-checks; fails closed; audits."""
    result: Dict[str, Any] = {
        "ok": False, "kind": "permission", "session_id": session_id,
        "request_id": request_id, "choice": choice, "error": "", "at": time.time(),
    }
    if not (session_id and request_id and choice):
        result["error"] = "invalid arguments"
        _audit(result)
        return result
    if choice not in ("once", "always", "deny"):
        result["error"] = "choice must be once, always, or deny"
        _audit(result)
        return result

    # Accept both "claude:<session_id>" and raw "<session_id>"
    lookup_session = session_id
    if session_id.startswith("claude:"):
        lookup_session = session_id[len("claude:"):]

    # Re-check: request must still be pending (waiting or decided)
    with _PENDING_LOCK:
        match = None
        for req in _PENDING:
            if req["session_id"] == lookup_session and req["request_id"] == request_id:
                match = req
                break
        if not match:
            result["error"] = "request no longer pending"
            _audit(result)
            return result

        # Build decision response
        behavior = "allow" if choice != "deny" else "deny"
        decision = {"behavior": behavior}
        if choice == "always":
            decision["updatedInput"] = match["input"]
            decision["updatedInput"]["_permission"] = "always"

        # Store decision and notify waiter
        match["decision"] = decision
        condition = match.get("condition")
        if condition:
            with condition:
                condition.notify_all()

    result["ok"] = True
    _audit(result)
    return result