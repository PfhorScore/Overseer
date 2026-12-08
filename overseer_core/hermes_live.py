"""Live Hermes gateway approvals and questions, read on explicit request only.

Hermes keeps pending approvals and clarify questions in the gateway process,
not in SQLite. The authoritative path on this install is:

  1. AF_UNIX control socket ``~/.hermes/gateway.sock`` -> ``identify`` (endpoint,
     instance id, profile id) and ``session-ticket`` (one-use, 30 s grant).
  2. WebSocket ``<api_origin>/api/ws`` with subprotocols
     ``hermes-gateway-v1`` + ``hermes-gateway-ticket.<ticket>``. No Origin
     header: the gateway's native interception refuses upgraded sockets that
     carry one.
  3. JSON-RPC verbs: ``session.active_list`` (which turns are waiting),
     ``approval.pending`` (exact command/description), and
     ``session.events.since`` (the generation stamp needed to answer).

Rules mirror ``live.py``: no auto-approve, re-check immediately before acting,
fail closed on every error, and write one 0600 audit line per attempt. This
module never starts a daemon, loads a model, or writes to Hermes config/state.
Every connection is short-lived and bounded by a small deadline.
"""

import json
import os
import socket
import time
from typing import Any, Dict, List, Optional, Tuple

from . import live

HERMES_HOME = os.path.expanduser(os.environ.get("HERMES_HOME", "~/.hermes"))
PROTOCOL = "hermes-gateway-v1"
TICKET_PREFIX = "hermes-gateway-ticket."
_DEADLINE = 1.5          # whole read, control socket + WS together
_RPC_TIMEOUT = 0.8       # one JSON-RPC round trip
_MAX_PROMPTS = 12


def _socket_path() -> Optional[str]:
    direct = os.path.join(HERMES_HOME, "gateway.sock")
    if os.path.exists(direct):
        return direct
    pointer = os.path.join(HERMES_HOME, "gateway.sock.path")
    try:
        with open(pointer, encoding="utf-8") as handle:
            target = handle.read().strip()
        return target if target and os.path.exists(target) else None
    except OSError:
        return None


def _control(verb: str, params: Optional[dict] = None) -> dict:
    """One JSON line in, one out. Never raises; returns {} on any failure."""
    path = _socket_path()
    if not path:
        return {}
    request = {"protocol": 1, "id": 1, "verb": verb}
    if params:
        request["params"] = params
    try:
        peer = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        peer.settimeout(_RPC_TIMEOUT)
        peer.connect(path)
        try:
            peer.sendall((json.dumps(request) + "\n").encode())
            raw = b""
            while b"\n" not in raw and len(raw) < 65536:
                chunk = peer.recv(65536)
                if not chunk:
                    break
                raw += chunk
        finally:
            peer.close()
        answer = json.loads(raw.split(b"\n", 1)[0])
    except (OSError, ValueError):
        return {}
    return answer if isinstance(answer, dict) and answer.get("ok") is True else {}


def _entry():
    """(ws, epoch, error). Opens one short-lived authenticated socket."""
    try:
        import websocket  # optional: absence must fail closed, not crash
    except ImportError:
        return None, "", "websocket-client not installed"

    identity = _control("identify").get("result", {})
    api_origin = identity.get("api_origin")
    instance_id = identity.get("instance_id")
    profile_id = identity.get("hermes_home")
    if not (api_origin and instance_id and profile_id):
        return None, "", "gateway identify unavailable"

    ticket = _control("session-ticket", {
        "profile_id": profile_id, "instance_id": instance_id,
        "purpose": "interactive", "scope": "host",
    }).get("result", {}).get("ticket")
    if not ticket:
        return None, "", "gateway ticket refused"

    url = api_origin.replace("https:", "wss:").replace("http:", "ws:") + "/api/ws"
    try:
        ws = websocket.create_connection(
            url,
            subprotocols=[PROTOCOL, TICKET_PREFIX + ticket],
            timeout=_RPC_TIMEOUT,
            suppress_origin=True,
        )
    except Exception as exc:
        return None, "", "gateway socket: %s" % type(exc).__name__
    return ws, str(identity.get("authority_epoch") or ""), None


def _rpc(ws, request_id: int, method: str, params: dict):
    """One JSON-RPC call. Drains event frames; returns the matching answer."""
    ws.send(json.dumps({
        "jsonrpc": "2.0", "id": request_id, "method": method, "params": params,
    }))
    while True:
        frame = json.loads(ws.recv())
        if not isinstance(frame, dict) or frame.get("id") != request_id:
            continue
        if "error" in frame:
            raise RuntimeError(str(frame["error"])[:120])
        return frame.get("result")


def _prompts_from_events(events: list, epoch: str) -> Dict[str, Dict[str, Any]]:
    """Map prompt_id -> {generation, question, choices} from replay frames."""
    out: Dict[str, Dict[str, Any]] = {}
    for frame in events or []:
        params = frame.get("params", {}) if isinstance(frame, dict) else {}
        kind = params.get("type")
        if kind not in ("approval.request", "clarify.request"):
            continue
        payload = params.get("payload") or {}
        prompt_id = payload.get("prompt_id")
        if not prompt_id:
            continue
        # The prompt frame carries the generation in its payload; older replay
        # copies may also stamp it on params. Accept either, but never guess.
        generation = payload.get("execution_generation", params.get("execution_generation"))
        if type(generation) is not int:
            continue
        out[str(prompt_id)] = {
            "generation": generation,
            "question": str(payload.get("question") or payload.get("description") or ""),
            "choices": [str(c) for c in (payload.get("choices") or [])],
            "multi": bool(payload.get("multi_select")),
        }
    return out


def _normalize(prompt_id: str, session_id: str, meta: Dict[str, Any],
               detail: Dict[str, Any], kind: str) -> Dict[str, Any]:
    generation = meta.get("generation")
    choices = detail.get("choices") or meta.get("choices") or []
    if kind == "clarify":
        action = "Question"
        description = meta.get("question") or detail.get("description") or "Hermes is waiting for an answer"
        resources = []
    else:
        action = detail.get("command") or "Command approval"
        description = detail.get("description") or "Hermes is waiting for approval"
        resources = [str(action)[:200]]
    return {
        "id": prompt_id,
        "session_id": session_id,
        "agent": "hermes",
        "kind": kind,
        "action": str(action),
        "resources": resources,
        "description": str(description),
        "choices": [str(c) for c in choices][:6],
        "generation": generation,
        "allow_permanent": bool(detail.get("allow_permanent")),
        "fields": [],
        "created": None,
        "age": None,
    }


def pending() -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Return (prompts, error). Never raises; never writes Hermes state."""
    started = time.monotonic()
    ws, epoch, err = _entry()
    if err or ws is None:
        return [], err
    try:
        def fresh() -> bool:
            return time.monotonic() - started < _DEADLINE

        active = _rpc(ws, 1, "session.active_list", {}) if fresh() else {}
        sessions = active.get("sessions", []) if isinstance(active, dict) else []
        waiting = [str(s["id"]) for s in sessions
                   if isinstance(s, dict) and s.get("status") == "waiting" and s.get("id")]
        out: List[Dict[str, Any]] = []
        for sid in waiting[:_MAX_PROMPTS]:
            if not fresh():
                break
            try:
                replay = _rpc(ws, 2, "session.events.since", {
                    "session_id": sid, "last_sequence": 0, "replay_epoch": epoch,
                }) or {}
                events = replay.get("events", []) if isinstance(replay, dict) else []
                meta = _prompts_from_events(events, epoch)

                approvals = _rpc(ws, 3, "approval.pending", {"session_id": sid}) or {}
                details = approvals.get("approvals", []) if isinstance(approvals, dict) else []
                for detail in details:
                    pid = str(detail.get("request_id") or "")
                    if not pid:
                        continue
                    out.append(_normalize(pid, sid, meta.get(pid, {}), detail, "hermes_approval"))
                # Clarify prompts have no read verb; the replay event is the only
                # source. Fail-closed in reply() if its generation is missing.
                for pid, m in meta.items():
                    if m.get("question") and not any(p["id"] == pid for p in out):
                        out.append(_normalize(pid, sid, m, {}, "hermes_clarify"))
            except (RuntimeError, ValueError, OSError):
                # One bad session must not hide the others or block a reply re-check.
                continue
        return out[:_MAX_PROMPTS], None
    except (RuntimeError, ValueError, OSError) as exc:
        return [], str(exc)[:120]
    finally:
        try:
            ws.close()
        except Exception:
            pass


def reply(session_id: str, prompt_id: str, choice: str,
          generation: Optional[int], kind: str = "hermes_approval") -> Dict[str, Any]:
    """Explicitly answer ONE Hermes prompt. Re-checks; fails closed; audits."""
    result: Dict[str, Any] = {
        "ok": False, "kind": kind, "session_id": session_id,
        "request_id": prompt_id, "choice": choice, "error": "", "at": time.time(),
    }
    if not (session_id and prompt_id and choice) or type(generation) is not int:
        result["error"] = "invalid arguments"
        live._audit(result)
        return result

    current, err = pending()
    if err:
        result["error"] = "re-check failed: " + err
        live._audit(result)
        return result
    match = next((p for p in current if p["id"] == prompt_id and
                  p["session_id"] == session_id), None)
    if not match:
        result["error"] = "prompt no longer pending"
        live._audit(result)
        return result
    if match["kind"] != kind or match["generation"] != generation:
        result["error"] = "prompt changed since it was shown"
        live._audit(result)
        return result
    if kind == "hermes_approval" and choice not in (match["choices"] or ["once", "deny"]):
        result["error"] = "choice not offered by this prompt"
        live._audit(result)
        return result

    ws, _epoch, err = _entry()
    if err or ws is None:
        result["error"] = err or "gateway socket unavailable"
        live._audit(result)
        return result
    try:
        method = "approval.respond" if kind == "hermes_approval" else "clarify.respond"
        field = "choice" if kind == "hermes_approval" else "answer"
        _rpc(ws, 1, method, {
            "session_id": session_id,
            "execution_generation": generation,
            "prompt_id": prompt_id,
            field: choice,
        })
    except (RuntimeError, ValueError, OSError) as exc:
        result["error"] = "reply failed: " + str(exc)[:120]
        live._audit(result)
        return result
    finally:
        try:
            ws.close()
        except Exception:
            pass

    result["ok"] = True
    live._audit(result)
    return result
