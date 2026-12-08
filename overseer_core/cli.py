"""Small debug CLI: `python3 -m overseer_core.cli --list` / --dump-json."""

import argparse
import json
import os
import sys
import tempfile
import time

from .collect import collect
from . import hermes_live
from . import live
from . import claude_live


# Hermes live state costs a short authenticated WS dial (~150 ms). Only pay it
# when the collector actually saw a recent Hermes session; an OpenCode-only
# desktop stays on the cheap HTTP path.
_HERMES_MAX_AGE = 10 * 60


def _format(row: dict) -> str:
    mark = {"busy": "*", "waiting": "?", "idle": " "}.get(row["state"], " ")
    age = row.get("age")
    age_s = "%dm" % (age // 60) if age is not None else "?"
    ctx = "%dk" % (row["context_tokens"] // 1000) if row["context_tokens"] else "-"
    wait = " WAIT %dm" % ((time.time() - row["wait_since"]) // 60) if row.get("wait_since") else ""
    return "%s %-8s %-34s %-7s %5s%s" % (
        mark, row["agent"], row["title"][:34], age_s, ctx, wait,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read-only agent session monitor")
    parser.add_argument("--list", action="store_true", help="print sessions as text")
    parser.add_argument("--json", action="store_true", help="print the snapshot as JSON to stdout")
    parser.add_argument("--dump-json", metavar="PATH", nargs="?", const="",
                        help="write an atomic JSON snapshot (default: state dir)")
    parser.add_argument("--warn", type=float, default=240.0)
    parser.add_argument("--limit", type=float, default=300.0)
    parser.add_argument("--approvals", action="store_true",
                        help="include live permission requests, forms, chat questions, and Hermes prompts")
    parser.add_argument("--no-chat-questions", action="store_true",
                        help="skip the bounded chat-question scan (Settings toggle)")
    parser.add_argument("--reply-session", help="session id of a pending request")
    parser.add_argument("--reply-id", help="request id of a pending request")
    parser.add_argument("--reply-choice", help="explicit answer for a permission or Hermes prompt")
    parser.add_argument("--reply-kind", default="permission",
                        choices=("permission", "form", "chat", "hermes_approval", "hermes_clarify", "claude_permission"))
    parser.add_argument("--reply-generation", type=int,
                        help="Hermes execution generation from the shown prompt")
    parser.add_argument("--reply-answer", help='JSON object of form fields, e.g. \'{"key":"value"}\'')
    parser.add_argument("--prompt-session", help="session id for an explicit free-text prompt")
    parser.add_argument("--prompt-text", help="short message to send; requires --prompt-session")
    args = parser.parse_args(argv)

    # Action path: explicit and isolated. It writes only after a re-check.
    if args.reply_choice or args.reply_answer:
        if not args.reply_session or not args.reply_id:
            print("error: a reply needs --reply-session and --reply-id", file=sys.stderr)
            return 2
        if args.reply_kind == "permission":
            if args.reply_choice not in ("once", "always", "reject", "deny"):
                print("error: permission choice must be once, always, reject, or deny", file=sys.stderr)
                return 2
            # Map reject to deny for claude
            choice = "deny" if args.reply_choice == "reject" else args.reply_choice
            if args.reply_session.startswith("claude:"):
                result = claude_live.reply(args.reply_session, args.reply_id, choice)
            else:
                result = live.reply(args.reply_session, args.reply_id, choice)
        elif args.reply_kind == "claude_permission":
            if args.reply_choice not in ("once", "always", "deny"):
                print("error: claude_permission choice must be once, always, or deny", file=sys.stderr)
                return 2
            result = claude_live.reply(args.reply_session, args.reply_id, args.reply_choice)
        elif args.reply_kind == "form":
            try:
                answer = json.loads(args.reply_answer or "{}")
            except ValueError:
                print("error: --reply-answer must be a JSON object", file=sys.stderr)
                return 2
            result = live.answer_form(args.reply_session, args.reply_id, answer)
        elif args.reply_kind == "chat":
            result = live.answer_chat(args.reply_session, args.reply_id,
                                      args.reply_choice or "")
        else:
            result = hermes_live.reply(args.reply_session, args.reply_id,
                                       args.reply_choice or "",
                                       args.reply_generation, args.reply_kind)
        print(json.dumps(result, separators=(",", ":")))
        return 0

    if args.prompt_text is not None:
        if not args.prompt_session:
            print("error: --prompt-text needs --prompt-session", file=sys.stderr)
            return 2
        print(json.dumps(live.prompt(args.prompt_session, args.prompt_text),
                         separators=(",", ":")))
        return 0

    snap = collect(warn=args.warn, limit=args.limit)
    data = snap.to_dict(args.warn, args.limit)
    if args.approvals:
        approvals, error = live.pending()
        forms, form_error = live.pending_forms()
        approvals = approvals + forms
        if error is None:
            error = form_error
        if not args.no_chat_questions:
            chat, chat_error = live.pending_chat_questions()
            approvals = approvals + chat
            if error is None:
                error = chat_error
        recent_hermes = any(
            row.get("agent") == "hermes"
            and (row.get("age") if row.get("age") is not None else _HERMES_MAX_AGE) < _HERMES_MAX_AGE
            for row in data["rows"]
        )
        if recent_hermes:
            hermes_prompts, hermes_error = hermes_live.pending()
            approvals = approvals + hermes_prompts
            if error is None:
                error = hermes_error
        # Always include Claude permissions
        claude_perms, claude_error = claude_live.pending()
        approvals = approvals + claude_perms
        if error is None:
            error = claude_error
        # Real requests first: demo fixtures are appended later by the UI and
        # must never bury one.
        data["approvals"] = approvals
        if error:
            data["approval_error"] = error

    if args.dump_json is not None:
        from .platform import state_dir
        path = args.dump_json or str(state_dir() / "snapshot.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".snapshot-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
            os.replace(tmp, path)
            os.chmod(path, 0o600)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        print(path)

    if args.json:
        print(json.dumps(data, separators=(",", ":")))
    elif args.list or not args.dump_json:
        for row in data["rows"]:
            print(_format(row))
        if data["warnings"]:
            for warning in data["warnings"]:
                print("WARN " + warning, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
