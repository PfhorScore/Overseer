#!/usr/bin/env python3
"""Minimal Overseer tray for Linux (CachyOS/Arch).

Read-only monitor + explicit, audited replies via overseer_core CLI.
No daemon, no model, no external network. Polls local snapshot every 5s.

Dependencies (Arch): python-gobject libappindicator-gtk3 (or ayatana)
Run: python3 linux/overseer_tray.py
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from overseer_core.platform import describe_focus, focus_command, load_focus_map

import gi

gi.require_version("Gtk", "3.0")
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator3
except ValueError:
    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3
try:
    gi.require_version("Notify", "0.7")
except ValueError:
    pass
from gi.repository import GLib, Gtk
try:
    from gi.repository import Notify
except Exception:  # optional on minimal systems
    Notify = None

PYTHON = sys.executable
POLL_MS = 5000
MAX_ROWS = 12
MAX_APPROVALS = 5


def run_cli(*args: str, timeout: float = 12.0) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    p = subprocess.run(
        [PYTHON, "-m", "overseer_core.cli", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    out = (p.stdout or "").strip()
    if not out:
        return {"ok": False, "error": (p.stderr or "").strip() or f"exit {p.returncode}"}
    try:
        return json.loads(out)
    except Exception:
        return {"ok": False, "error": out[:300]}


def open_target(target: dict | None) -> str:
    if not isinstance(target, dict):
        return "No focus target"
    cmd = focus_command(target, load_focus_map())
    if not cmd:
        return f"No safe focus action for {describe_focus(target)}"
    try:
        subprocess.Popen(cmd)
        return f"Opened {describe_focus(target)[:80]}"
    except Exception as exc:
        return f"Focus failed: {exc}"


def age_text(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h"


class OverseerTray:
    def __init__(self) -> None:
        if Notify is not None:
            try:
                Notify.init("Overseer")
            except Exception:
                pass
        self.indicator = AppIndicator3.Indicator.new(
            "overseer", "utilities-system-monitor-symbolic", AppIndicator3.IndicatorCategory.APPLICATION_STATUS
        )
        self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
        self.menu = Gtk.Menu()
        self.indicator.set_menu(self.menu)
        self.last_snapshot: dict = {}
        self.last_approval_ids: set[str] = set()
        self.status_item = Gtk.MenuItem(label="Overseer: starting…")
        self.status_item.set_sensitive(False)
        self.menu.append(self.status_item)
        self.menu.append(Gtk.SeparatorMenuItem())
        self.rows_header = Gtk.MenuItem(label="Sessions")
        self.rows_header.set_sensitive(False)
        self.menu.append(self.rows_header)
        self.row_items: list[Gtk.MenuItem] = []
        for _ in range(MAX_ROWS):
            item = Gtk.MenuItem(label="")
            item.connect("activate", self.on_focus_row)
            item.set_visible(False)
            self.menu.append(item)
            self.row_items.append(item)
        self.menu.append(Gtk.SeparatorMenuItem())
        self.approvals_header = Gtk.MenuItem(label="Decisions")
        self.approvals_header.set_sensitive(False)
        self.menu.append(self.approvals_header)
        self.approval_items: list[Gtk.MenuItem] = []
        for _ in range(MAX_APPROVALS):
            item = Gtk.MenuItem(label="")
            item.set_submenu(Gtk.Menu())
            item.set_visible(False)
            self.menu.append(item)
            self.approval_items.append(item)
        self.menu.append(Gtk.SeparatorMenuItem())
        refresh = Gtk.MenuItem(label="Refresh now")
        refresh.connect("activate", lambda *_: self.refresh())
        self.menu.append(refresh)
        quit_item = Gtk.MenuItem(label="Quit")
        quit_item.connect("activate", lambda *_: Gtk.main_quit())
        self.menu.append(quit_item)
        self.menu.show_all()
        for item in self.row_items + self.approval_items:
            item.set_visible(False)
        GLib.timeout_add(POLL_MS, self.refresh)
        self.refresh()

    def refresh(self) -> bool:
        threading.Thread(target=self._refresh_worker, daemon=True).start()
        return True

    def _refresh_worker(self) -> None:
        snap = run_cli("--json", "--approvals")
        GLib.idle_add(self.apply_snapshot, snap)

    def apply_snapshot(self, snap: dict) -> bool:
        if "rows" not in snap:
            self.status_item.set_label(f"Overseer: {snap.get('error','collector error')}")
            return False
        self.last_snapshot = snap
        counts = snap.get("counts") or {}
        approvals = snap.get("approvals") or []
        busy = int(counts.get("busy", 0))
        waiting = int(counts.get("waiting", 0))
        idle = int(counts.get("idle", 0))
        self.indicator.set_label(f" {len(approvals) or busy or ''} " if (approvals or busy) else "", " 99 ")
        err = snap.get("approval_error")
        status = f"busy {busy} · wait {waiting} · idle {idle} · decisions {len(approvals)}"
        if err:
            status += f" · err: {str(err)[:50]}"
        self.status_item.set_label(status)

        rows = (snap.get("rows") or [])[:MAX_ROWS]
        for i, item in enumerate(self.row_items):
            if i >= len(rows):
                item.set_visible(False)
                item.set_label("")
                continue
            row = rows[i]
            mark = {"busy": "*", "waiting": "!", "idle": "·"}.get(row.get("state"), " ")
            title = str(row.get("title") or row.get("agent") or "?")[:45]
            item.set_label(f"{mark} [{row.get('agent','?')}] {title} ({age_text(row.get('age'))})")
            item.set_data("row", row)
            item.set_visible(True)

        new_ids = {str(a.get("id")) for a in approvals if a.get("id")}
        for a in approvals[:MAX_APPROVALS]:
            aid = str(a.get("id"))
            if aid and aid not in self.last_approval_ids and Notify is not None:
                try:
                    Notify.Notification.new("Overseer decision", str(a.get("description") or a.get("action") or "Needs decision")[:160], "dialog-warning").show()
                except Exception:
                    pass
        self.last_approval_ids = new_ids

        for i, item in enumerate(self.approval_items):
            if i >= len(approvals):
                item.set_visible(False)
                continue
            a = approvals[i]
            label = f"[{a.get('kind','?')}] {str(a.get('action') or a.get('description') or 'decision')[:50]}"
            item.set_label(label)
            submenu = Gtk.Menu()
            for choice in self.choices_for(a):
                ci = Gtk.MenuItem(label=choice["label"])
                ci.connect("activate", self.on_answer, a, choice)
                submenu.append(ci)
            submenu.show_all()
            item.set_submenu(submenu)
            item.set_visible(True)

        self.menu.show_all()
        for item in self.row_items + self.approval_items:
            if not item.get_label():
                item.set_visible(False)
        return False

    def choices_for(self, approval: dict) -> list[dict]:
        kind = approval.get("kind")
        if kind in ("permission", "hermes_approval"):
            return [
                {"label": "Allow once", "choice": "once"},
                {"label": "Always allow (explicit)", "choice": "always"},
                {"label": "Reject", "choice": "reject"},
            ]
        if kind == "hermes_clarify":
            opts = approval.get("options") or []
            out = [{"label": str(o)[:80], "choice": str(o)} for o in opts[:8]]
            out.append({"label": "Reply with text…", "choice": "__text__"})
            return out
        if kind == "chat":
            return [{"label": "Reply with text…", "choice": "__text__"}]
        if kind == "form":
            return [{"label": "Answer form…", "choice": "__form__"}]
        return []

    def on_focus_row(self, item: Gtk.MenuItem) -> None:
        row = item.get_data("row") or {}
        msg = open_target(row.get("focus"))
        self.status_item.set_label(msg[:120])

    def _prompt_text(self, title: str, message: str, default: str = "") -> str | None:
        dialog = Gtk.MessageDialog(transient_for=None, flags=0, message_type=Gtk.MessageType.QUESTION,
                                   buttons=Gtk.ButtonsType.OK_CANCEL, text=title)
        dialog.format_secondary_text(message[:500])
        entry = Gtk.Entry()
        entry.set_text(default)
        entry.set_activates_default(True)
        box = dialog.get_content_area()
        box.add(entry)
        dialog.set_default_response(Gtk.ResponseType.OK)
        box.show_all()
        response = dialog.run()
        text = entry.get_text()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return None
        return text

    def _prompt_form(self, approval: dict) -> dict | None:
        fields = approval.get("fields") or []
        if not fields:
            return None
        dialog = Gtk.Dialog(title="Answer Overseer form", transient_for=None, flags=0)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OK, Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        widgets: dict[str, tuple[str, object]] = {}
        for field in fields:
            if not isinstance(field, dict):
                continue
            key = str(field.get("key") or "")
            if not key:
                continue
            label = Gtk.Label(label=str(field.get("title") or key))
            label.set_xalign(0)
            box.add(label)
            options = field.get("options") or []
            if options:
                combo = Gtk.ComboBoxText()
                for opt in options:
                    if isinstance(opt, dict):
                        combo.append(str(opt.get("value") or ""), str(opt.get("label") or opt.get("value") or ""))
                if combo.get_active() < 0:
                    combo.set_active(0)
                box.add(combo)
                widgets[key] = ("combo", combo)
            else:
                entry = Gtk.Entry()
                box.add(entry)
                widgets[key] = ("entry", entry)
        box.show_all()
        response = dialog.run()
        answer: dict[str, object] = {}
        if response == Gtk.ResponseType.OK:
            for key, (kind, widget) in widgets.items():
                if kind == "combo":
                    value = widget.get_active_id() or widget.get_active_text() or ""
                else:
                    value = widget.get_text()
                if str(value).strip():
                    answer[key] = value
        dialog.destroy()
        return answer if response == Gtk.ResponseType.OK else None

    def on_answer(self, _item: Gtk.MenuItem, approval: dict, choice: dict) -> None:
        if str(approval.get("id", "")).startswith("demo-"):
            self.status_item.set_label("Demo card — not sent")
            return

        kind = str(approval.get("kind") or "permission")
        args = [
            "--reply-session", str(approval.get("session_id") or ""),
            "--reply-id", str(approval.get("id") or ""),
            "--reply-kind", kind,
        ]

        selected = choice.get("choice")
        if selected == "__text__":
            prompt = str(approval.get("description") or approval.get("action") or "Reply")
            text = self._prompt_text("Reply to Overseer decision", prompt)
            if text is None:
                return
            args += ["--reply-choice", text]
        elif selected == "__form__":
            answer = self._prompt_form(approval)
            if answer is None:
                return
            args += ["--reply-answer", json.dumps(answer, separators=(",", ":"))]
        elif not selected:
            self.status_item.set_label("No action selected")
            return
        else:
            if selected == "always":
                dialog = Gtk.MessageDialog(
                    transient_for=None,
                    flags=0,
                    message_type=Gtk.MessageType.WARNING,
                    buttons=Gtk.ButtonsType.YES_NO,
                    text="Always allow this action?",
                )
                dialog.format_secondary_text(
                    "This saves a persistent allow rule on the agent side. Only do this if you trust this exact action."
                )
                response = dialog.run()
                dialog.destroy()
                if response != Gtk.ResponseType.YES:
                    return
            args += ["--reply-choice", str(selected)]

        if approval.get("generation") is not None:
            args += ["--reply-generation", str(approval["generation"])]
        result = run_cli(*args, timeout=20.0)
        msg = "Sent" if result.get("ok") else f"Failed: {result.get('error','unknown')}"
        self.status_item.set_label(msg[:120])
        self.refresh()


def main() -> int:
    OverseerTray()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
