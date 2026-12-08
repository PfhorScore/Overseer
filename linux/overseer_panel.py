#!/usr/bin/env python3
"""Overseer Linux panel (CachyOS/Arch).

A GTK panel that aims for practical feature parity with the macOS app:
- grouped sessions by harness
- per-harness collapse/show-all
- subagent expansion
- decision cards (permission/form/chat/hermes) with explicit replies
- dangerous-work cards
- settings (subagents/chat questions/notifications/demo cards)
- local notifications (best-effort)
- safe focus actions

Read-only monitor. No auto-actions. Core enforces re-check/fail-closed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator3
except ValueError:
    try:
        gi.require_version("AppIndicator3", "0.1")
        from gi.repository import AppIndicator3
    except ValueError:
        AppIndicator3 = None
try:
    gi.require_version("Notify", "0.7")
except ValueError:
    pass
from gi.repository import Gdk, GLib, Gtk
try:
    from gi.repository import Notify
except Exception:
    Notify = None

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from overseer_core.platform import config_dir, describe_focus, ensure_private_dir, ensure_private_file, focus_command, load_focus_map, state_dir
from overseer_core import live

PYTHON = sys.executable
POLL_MS = 5000
SETTINGS_PATH = config_dir() / "settings.json"
DEFAULT_SETTINGS = {
    "showSubagents": True,
    "chatQuestions": True,
    "cardNotifications": False,
    "demoCards": False,
}


def load_settings() -> dict[str, Any]:
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**DEFAULT_SETTINGS, **data}
    except Exception:
        pass
    return dict(DEFAULT_SETTINGS)


def save_settings(settings: dict[str, Any]) -> None:
    ensure_private_dir(SETTINGS_PATH.parent)
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def run_cli(*args: str, timeout: float = 12.0) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    p = subprocess.run(
        [PYTHON, "-m", "overseer_core.cli", *args],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=timeout,
    )
    out = (p.stdout or "").strip()
    if not out:
        return {"ok": False, "error": (p.stderr or "").strip() or f"exit {p.returncode}"}
    try:
        return json.loads(out)
    except Exception:
        return {"ok": False, "error": out[:400]}


def age_text(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def state_markup(state: str) -> str:
    if state == "waiting":
        return '<span foreground="#d97706">●</span>'
    if state == "busy":
        return '<span foreground="#3b82f6">●</span>'
    return '<span foreground="#8a8a8a">○</span>'


def display_title(title: str | None) -> str:
    t = (title or "").strip() or "Session"
    return t[:90]


def demo_approvals(now: float) -> list[dict[str, Any]]:
    return [
        {
            "id": "demo-perm-1", "session_id": "demo-session-1", "agent": "opencode",
            "kind": "permission", "action": "read", "resources": ["/Users/demo/project/README.md"],
            "description": "Read project README (demo)", "created": now - 30, "age": 30,
        },
        {
            "id": "demo-form-2", "session_id": "demo-session-2", "agent": "opencode",
            "kind": "form", "action": "Choose deploy target", "resources": [],
            "description": "Demo form", "fields": [
                {"key": "target", "title": "Target", "type": "select", "required": True,
                 "options": [{"value": "staging", "label": "Staging"}, {"value": "prod", "label": "Production"}], "multi": False}
            ],
            "created": now - 20, "age": 20,
        },
        {
            "id": "demo-chat-3", "session_id": "demo-session-3", "agent": "opencode",
            "kind": "chat", "action": "Session: Overseer demo", "resources": ["Overseer demo"],
            "description": "Should I also add a Linux settings panel? (demo)", "created": now - 10, "age": 10,
        },
        {
            "id": "demo-hermes-4", "session_id": "demo-session-4", "agent": "hermes",
            "kind": "hermes_clarify", "action": "Hermes question", "resources": [],
            "description": "Which option should I use? (demo)", "options": ["Option A", "Option B"],
            "generation": 1, "created": now - 5, "age": 5,
        },
    ]


def demo_rows(now: float) -> list[dict[str, Any]]:
    return [
        {
            "key": "demo:danger-1", "agent": "opencode", "harness": "OpenCode", "agent_kind": "build",
            "title": "Demo dangerous work", "state": "busy", "age": 25, "last_activity": now - 25,
            "context_tokens": 12000, "cwd": "/tmp/demo", "active_tools": [{"name": "shell", "detail": "rm -rf build/", "dangerous": True}],
            "approved_actions": [], "subagents": [], "focus": None,
        }
    ]


class OverseerPanel(Gtk.Window):
    def __init__(self) -> None:
        super().__init__(title="Overseer")
        self.set_default_size(430, 700)
        self.set_border_width(8)
        self.settings = load_settings()
        self.snapshot: dict[str, Any] = {}
        self.rows: list[dict[str, Any]] = []
        self.approvals: list[dict[str, Any]] = []
        self.error = ""
        self.last_notice_ids: set[str] = set()
        self.notice_primed = False
        self.history: dict[str, list[tuple[float, float]]] = {}
        self.collapsed_harnesses: set[str] = set()
        self.show_all_harnesses: set[str] = set()
        self.expanded_subagents: set[str] = set()
        self.selected_row: dict[str, Any] | None = None
        self.approval_index = 0

        if Notify is not None:
            try:
                Notify.init("Overseer")
            except Exception:
                pass

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add(outer)

        header = Gtk.Box(spacing=6)
        outer.pack_start(header, False, False, 0)
        title = Gtk.Label(label="Overseer")
        title.set_xalign(0)
        title.get_style_context().add_class("title")
        header.pack_start(title, False, False, 0)
        self.status_label = Gtk.Label(label="starting…")
        self.status_label.set_xalign(0)
        self.status_label.set_ellipsize(3)  # PANGO_ELLIPSIZE_END
        header.pack_start(self.status_label, True, True, 0)
        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        refresh_btn.set_tooltip_text("Refresh")
        refresh_btn.connect("clicked", lambda *_: self.refresh())
        header.pack_start(refresh_btn, False, False, 0)
        settings_btn = Gtk.Button.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.BUTTON)
        settings_btn.set_tooltip_text("Settings")
        settings_btn.connect("clicked", self.on_settings)
        header.pack_start(settings_btn, False, False, 0)

        self.banner = Gtk.Label(label="")
        self.banner.set_xalign(0)
        self.banner.set_line_wrap(True)
        outer.pack_start(self.banner, False, False, 0)

        self.notebook = Gtk.Notebook()
        outer.pack_start(self.notebook, True, True, 0)

        self.main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.active_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for label, box in [("Main", self.main_box), ("Active", self.active_box), ("Detail", self.detail_box)]:
            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            wrap.set_border_width(6)
            wrap.pack_start(box, False, False, 0)
            sc.add(wrap)
            self.notebook.append_page(sc, Gtk.Label(label=label))

        self.footer = Gtk.Label(label="")
        self.footer.set_xalign(0)
        self.footer.set_line_wrap(True)
        outer.pack_start(self.footer, False, False, 0)

        self.connect("delete-event", self.on_delete)
        self.show_all()
        self.refresh()
        GLib.timeout_add(POLL_MS, self.refresh)

        self.indicator = None
        if AppIndicator3 is not None:
            try:
                self.indicator = AppIndicator3.Indicator.new(
                    "overseer", "utilities-system-monitor-symbolic", AppIndicator3.IndicatorCategory.APPLICATION_STATUS
                )
                self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
                menu = Gtk.Menu()
                show = Gtk.MenuItem(label="Show/Hide Overseer")
                show.connect("activate", lambda *_: self.toggle_visible())
                menu.append(show)
                quit_item = Gtk.MenuItem(label="Quit")
                quit_item.connect("activate", lambda *_: Gtk.main_quit())
                menu.append(quit_item)
                menu.show_all()
                self.indicator.set_menu(menu)
            except Exception:
                self.indicator = None

    def on_delete(self, *_args):
        # Keep running in tray if indicator exists.
        if self.indicator is not None:
            self.hide()
            return True
        Gtk.main_quit()
        return False

    def toggle_visible(self):
        if self.is_visible():
            self.hide()
        else:
            self.show_all()
            self.present()

    # ---------- data ----------

    def refresh(self):
        threading.Thread(target=self._refresh_worker, daemon=True).start()
        return True

    def _refresh_worker(self):
        settings = dict(self.settings)
        args = ["--json", "--approvals"]
        if not settings.get("chatQuestions", True):
            args.append("--no-chat-questions")
        snap = run_cli(*args, timeout=15.0)
        GLib.idle_add(self.apply_snapshot, snap)

    def apply_snapshot(self, snap: dict[str, Any]):
        if "rows" not in snap:
            self.error = str(snap.get("error") or "collector failed")
            self.footer.set_text(self.error)
            return False
        now = time.time()
        self.snapshot = snap
        rows = list(snap.get("rows") or [])
        approvals = list(snap.get("approvals") or [])
        if self.settings.get("demoCards"):
            rows = rows + demo_rows(now)
            approvals = approvals + demo_approvals(now)
        self.rows = rows
        self.approvals = approvals
        self.error = str(snap.get("approval_error") or "")
        self.record_history(rows, now)
        self.update_status()
        self.maybe_notify(approvals)
        self.rebuild_all()
        return False

    def record_history(self, rows: list[dict[str, Any]], now: float) -> None:
        for row in rows:
            key = str(row.get("key") or "")
            if not key:
                continue
            hist = self.history.setdefault(key, [])
            score = 0.0
            state = row.get("state")
            if state == "busy":
                score = 1.0
            elif state == "waiting":
                score = 0.7
            hist.append((now, score))
            cutoff = now - 1800
            self.history[key] = [p for p in hist if p[0] >= cutoff][-120:]

    def update_status(self) -> None:
        counts = self.snapshot.get("counts") or {}
        b = int(counts.get("busy", 0))
        w = int(counts.get("waiting", 0))
        i = int(counts.get("idle", 0))
        a = len(self.approvals)
        text = f"busy {b} · wait {w} · idle {i} · decisions {a}"
        if self.error:
            text += f" · {self.error[:80]}"
        self.status_label.set_text(text)
        if self.indicator is not None:
            try:
                self.indicator.set_label(f" {a or b or ''} ", " 99 ")
            except Exception:
                pass

    def bump_approval(self, delta: int) -> None:
        n = len(self.approvals)
        if n == 0:
            self.approval_index = 0
        else:
            self.approval_index = (getattr(self, 'approval_index', 0) + delta) % n
        self.rebuild_all()

    def maybe_notify(self, approvals: list[dict[str, Any]]) -> None:
        ids = {str(a.get("id")) for a in approvals if a.get("id")}
        if not self.notice_primed:
            self.last_notice_ids = ids
            self.notice_primed = True
            return
        if not self.settings.get("cardNotifications"):
            self.last_notice_ids = ids
            return
        new = [a for a in approvals if str(a.get("id")) in (ids - self.last_notice_ids)]
        self.last_notice_ids = ids
        if not new or Notify is None:
            return
        a = new[0]
        title = "Overseer decision"
        body = str(a.get("description") or a.get("action") or "Needs decision")[:160]
        try:
            Notify.Notification.new(title, body, "dialog-warning").show()
        except Exception:
            pass

    # ---------- UI helpers ----------

    def clear_box(self, box: Gtk.Box) -> None:
        for child in box.get_children():
            box.remove(child)

    def add_section(self, parent: Gtk.Box, title: str, count: int | None = None) -> Gtk.Box:
        frame = Gtk.Frame()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        outer.set_border_width(8)
        frame.add(outer)
        lbl = Gtk.Label()
        txt = title if count is None else f"{title} ({count})"
        lbl.set_markup(f"<b>{GLib.markup_escape_text(txt)}</b>")
        lbl.set_xalign(0)
        outer.pack_start(lbl, False, False, 0)
        parent.pack_start(frame, False, False, 0)
        return outer

    def button(self, label: str, cb, tooltip: str | None = None) -> Gtk.Button:
        b = Gtk.Button(label=label)
        if tooltip:
            b.set_tooltip_text(tooltip)
        b.connect("clicked", lambda *_: cb())
        return b

    def link_button(self, label: str, cb) -> Gtk.LinkButton:
        b = Gtk.Button(label=label)
        b.set_relief(Gtk.ReliefStyle.NONE)
        b.connect("clicked", lambda *_: cb())
        return b

    def rebuild_all(self) -> None:
        for box in (self.main_box, self.active_box, self.detail_box):
            self.clear_box(box)
        self.build_main()
        self.build_active()
        self.build_detail()
        self.show_all()

    # ---------- main view ----------

    def build_main(self) -> None:
        # Decisions
        approvals = self.approvals
        sec = self.add_section(self.main_box, "Needs your decision", len(approvals))
        if not approvals:
            sec.pack_start(Gtk.Label(label="No decisions right now", xalign=0), False, False, 0)
        else:
            self.approval_index = getattr(self, 'approval_index', 0)
            if self.approval_index >= len(approvals):
                self.approval_index = 0
            nav = Gtk.Box(spacing=6)
            sec.pack_start(nav, False, False, 0)
            nav.pack_start(Gtk.Label(label=f"Decision {self.approval_index+1} of {len(approvals)}", xalign=0), True, True, 0)
            prevb = Gtk.Button(label="‹")
            nextb = Gtk.Button(label="›")
            prevb.connect("clicked", lambda *_: self.bump_approval(-1))
            nextb.connect("clicked", lambda *_: self.bump_approval(1))
            nav.pack_start(prevb, False, False, 0)
            nav.pack_start(nextb, False, False, 0)
            self.build_approval_card(sec, approvals[self.approval_index])

        # Dangerous
        dangerous = [r for r in self.rows if any(t.get("dangerous") for t in (r.get("active_tools") or []))]
        dsec = self.add_section(self.main_box, "Dangerous work in flight", len(dangerous))
        if not dangerous:
            dsec.pack_start(Gtk.Label(label="Nothing dangerous running", xalign=0), False, False, 0)
        else:
            for row in dangerous[:10]:
                self.build_row(dsec, row, compact=False, show_harness=True)

        # Sessions grouped by harness
        groups = self.group_rows(self.rows)
        ssec = self.add_section(self.main_box, "Sessions", len(self.rows))
        if not groups:
            ssec.pack_start(Gtk.Label(label="No live sessions", xalign=0), False, False, 0)
        for group in groups:
            self.build_group(ssec, group)

        if self.error:
            self.footer.set_text(self.error)
        else:
            self.footer.set_text("Read-only monitor. Replies are explicit and audited.")

    def group_rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            harness = str(row.get("harness") or row.get("agent") or "agent")
            g = grouped.setdefault(harness, {"harness": harness, "rows": []})
            g["rows"].append(row)
        groups = list(grouped.values())
        for g in groups:
            g["rows"].sort(key=lambda r: (0 if r.get("state") == "waiting" else 1 if r.get("state") == "busy" else 2, -(r.get("last_activity") or 0)))
        groups.sort(key=lambda g: max((r.get("last_activity") or 0) for r in g["rows"]), reverse=True)
        return groups

    def build_group(self, parent: Gtk.Box, group: dict[str, Any]) -> None:
        harness = str(group["harness"])
        rows = list(group["rows"])
        collapsed = harness in self.collapsed_harnesses
        show_all = harness in self.show_all_harnesses
        shown = rows if show_all else rows[:3]

        header = Gtk.Box(spacing=6)
        parent.pack_start(header, False, False, 0)
        arrow = "▶" if collapsed else "▼"
        name = Gtk.Label()
        name.set_markup(f"<b>{GLib.markup_escape_text(harness)}</b> <span foreground='#888'>{len(rows)}</span>")
        name.set_xalign(0)
        btn = Gtk.Button(label=arrow)
        btn.set_relief(Gtk.ReliefStyle.NONE)
        btn.connect("clicked", lambda *_: self.toggle_collapsed(harness))
        header.pack_start(btn, False, False, 0)
        header.pack_start(name, True, True, 0)
        if len(rows) > 3 and not collapsed:
            toggle = Gtk.Button(label="Show less" if show_all else f"Show all {len(rows)}")
            toggle.set_relief(Gtk.ReliefStyle.NONE)
            toggle.connect("clicked", lambda *_: self.toggle_show_all(harness))
            header.pack_start(toggle, False, False, 0)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_margin_start(18)
        parent.pack_start(box, False, False, 0)
        if collapsed:
            # show newest non-subagent-like row as compact preview
            preview = rows[0] if rows else None
            if preview:
                self.build_row(box, preview, compact=True, show_harness=False)
            return
        for row in shown:
            self.build_row(box, row, compact=False, show_harness=False)

    def toggle_collapsed(self, harness: str) -> None:
        if harness in self.collapsed_harnesses:
            self.collapsed_harnesses.remove(harness)
        else:
            self.collapsed_harnesses.add(harness)
        self.rebuild_all()

    def toggle_show_all(self, harness: str) -> None:
        if harness in self.show_all_harnesses:
            self.show_all_harnesses.remove(harness)
        else:
            self.show_all_harnesses.add(harness)
        self.rebuild_all()

    def build_row(self, parent: Gtk.Box, row: dict[str, Any], compact: bool, show_harness: bool) -> None:
        line = Gtk.Box(spacing=6)
        parent.pack_start(line, False, False, 0)
        mark = Gtk.Label()
        mark.set_markup(state_markup(str(row.get("state") or "idle")))
        line.pack_start(mark, False, False, 0)

        title = display_title(row.get("title"))
        if show_harness:
            title = f"[{row.get('harness') or row.get('agent')}] {title}"
        btn = Gtk.Button(label=title)
        btn.set_relief(Gtk.ReliefStyle.NONE)
        btn.get_child().set_xalign(0)
        btn.set_tooltip_text("Focus session")
        btn.connect("clicked", lambda *_: self.focus_row(row))
        line.pack_start(btn, True, True, 0)

        age = Gtk.Label(label=age_text(row.get("age")))
        age.set_xalign(1)
        line.pack_start(age, False, False, 0)

        info = Gtk.Button(label="ⓘ")
        info.set_relief(Gtk.ReliefStyle.NONE)
        info.set_tooltip_text("Details")
        info.connect("clicked", lambda *_: self.show_detail(row))
        line.pack_start(info, False, False, 0)

        if not compact and self.settings.get("showSubagents"):
            subs = row.get("subagents") or []
            if subs:
                key = str(row.get("key") or "")
                expanded = key in self.expanded_subagents
                tbtn = Gtk.Button(label=("▾" if expanded else "▸") + f" {len(subs)} sub")
                tbtn.set_relief(Gtk.ReliefStyle.NONE)
                tbtn.connect("clicked", lambda _btn, k=key: self.toggle_subagents(k))
                line.pack_start(tbtn, False, False, 0)
                if expanded:
                    subbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    subbox.set_margin_start(26)
                    parent.pack_start(subbox, False, False, 0)
                    for sub in subs:
                        self.build_subrow(subbox, sub)

    def build_subrow(self, parent: Gtk.Box, sub: dict[str, Any]) -> None:
        line = Gtk.Box(spacing=6)
        parent.pack_start(line, False, False, 0)
        mark = Gtk.Label()
        mark.set_markup(state_markup(str(sub.get("state") or "idle")))
        line.pack_start(mark, False, False, 0)
        lbl = Gtk.Label(label=display_title(sub.get("title")), xalign=0)
        line.pack_start(lbl, True, True, 0)
        age = Gtk.Label(label=age_text(sub.get("age")))
        line.pack_start(age, False, False, 0)
        b = Gtk.Button(label="Open")
        b.set_relief(Gtk.ReliefStyle.NONE)
        b.connect("clicked", lambda *_: self.focus_target(sub.get("focus"), sub.get("title") or "subagent"))
        line.pack_start(b, False, False, 0)

    def toggle_subagents(self, key: str) -> None:
        if key in self.expanded_subagents:
            self.expanded_subagents.remove(key)
        else:
            self.expanded_subagents.add(key)
        self.rebuild_all()

    # ---------- decisions ----------

    def build_approval_card(self, parent: Gtk.Box, approval: dict[str, Any]) -> None:
        card = Gtk.Frame()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(8)
        card.add(box)
        parent.pack_start(card, False, False, 0)

        kind = str(approval.get("kind") or "permission")
        title = {
            "permission": "Permission request",
            "form": "Form question",
            "chat": "Chat question (heuristic)",
            "hermes_approval": "Hermes approval",
            "hermes_clarify": "Hermes clarify",
        }.get(kind, kind)
        hdr = Gtk.Label()
        hdr.set_markup(f"<b>{GLib.markup_escape_text(title)}</b> <span foreground='#888'>{GLib.markup_escape_text(str(approval.get('agent') or ''))}</span>")
        hdr.set_xalign(0)
        box.pack_start(hdr, False, False, 0)

        action = str(approval.get("action") or "")
        desc = str(approval.get("description") or "")
        for text in [action, desc]:
            if text:
                lbl = Gtk.Label(label=text[:500], xalign=0)
                lbl.set_line_wrap(True)
                lbl.set_selectable(True)
                box.pack_start(lbl, False, False, 0)

        resources = approval.get("resources") or []
        if resources:
            r = Gtk.Label(label="Resources:\n" + "\n".join("• " + str(x)[:200] for x in resources[:8]), xalign=0)
            r.set_line_wrap(True)
            r.set_selectable(True)
            box.pack_start(r, False, False, 0)

        warn = Gtk.Label(label="Untrusted agent content — verify before acting.", xalign=0)
        warn.set_markup("<span foreground='#b45309'>Untrusted agent content — verify before acting.</span>")
        box.pack_start(warn, False, False, 0)

        btns = Gtk.Box(spacing=6)
        box.pack_start(btns, False, False, 0)

        if kind == "permission":
            btns.pack_start(self.button("Allow once", lambda a=approval: self.reply_choice(a, "once")), False, False, 0)
            btns.pack_start(self.button("Always allow…", lambda a=approval: self.reply_choice(a, "always")), False, False, 0)
            btns.pack_start(self.button("Reject", lambda a=approval: self.reply_choice(a, "reject")), False, False, 0)
        elif kind == "hermes_approval":
            btns.pack_start(self.button("Allow once", lambda a=approval: self.reply_choice(a, "once")), False, False, 0)
            btns.pack_start(self.button("Always allow…", lambda a=approval: self.reply_choice(a, "always")), False, False, 0)
            btns.pack_start(self.button("Deny", lambda a=approval: self.reply_choice(a, "reject")), False, False, 0)
        elif kind == "hermes_clarify":
            opts = approval.get("options") or []
            for opt in opts[:8]:
                btns.pack_start(self.button(str(opt)[:40], lambda a=approval, o=opt: self.reply_choice(a, str(o))), False, False, 0)
            btns.pack_start(self.button("Reply text…", lambda a=approval: self.reply_text(a)), False, False, 0)
        elif kind == "chat":
            entry = Gtk.Entry()
            entry.set_placeholder_text("Type explicit reply…")
            box.pack_start(entry, False, False, 0)
            send = Gtk.Button(label="Send reply")
            send.connect("clicked", lambda *_: self.reply_text(approval, entry.get_text()))
            btns.pack_start(send, False, False, 0)
            box.pack_start(Gtk.Label(label="Heuristic: only sends your exact text after re-check.", xalign=0), False, False, 0)
        elif kind == "form":
            self.build_form_fields(box, btns, approval)

        meta = f"id {str(approval.get('id') or '')[:20]} · session {str(approval.get('session_id') or '')[:12]} · age {age_text(approval.get('age'))}"
        box.pack_start(Gtk.Label(label=meta, xalign=0), False, False, 0)

    def build_form_fields(self, box: Gtk.Box, btns: Gtk.Box, approval: dict[str, Any]) -> None:
        widgets: dict[str, tuple[str, Any]] = {}
        for field in (approval.get("fields") or []):
            if not isinstance(field, dict):
                continue
            key = str(field.get("key") or "")
            if not key:
                continue
            lbl = Gtk.Label(label=str(field.get("title") or key) + (" *" if field.get("required") else ""), xalign=0)
            box.pack_start(lbl, False, False, 0)
            options = field.get("options") or []
            ftype = str(field.get("type") or "string")
            if options and field.get("multi"):
                # simple multi-select via checkbuttons
                checks = []
                for opt in options:
                    if isinstance(opt, dict):
                        cb = Gtk.CheckButton(label=str(opt.get("label") or opt.get("value") or ""))
                        cb._value = str(opt.get("value") or "")
                        box.pack_start(cb, False, False, 0)
                        checks.append(cb)
                widgets[key] = ("multi", checks)
            elif options:
                combo = Gtk.ComboBoxText()
                for opt in options:
                    if isinstance(opt, dict):
                        combo.append(str(opt.get("value") or ""), str(opt.get("label") or opt.get("value") or ""))
                combo.set_active(0)
                box.pack_start(combo, False, False, 0)
                widgets[key] = ("combo", combo)
            elif ftype in ("bool", "boolean"):
                cb = Gtk.CheckButton(label="Yes")
                box.pack_start(cb, False, False, 0)
                widgets[key] = ("bool", cb)
            else:
                entry = Gtk.Entry()
                box.pack_start(entry, False, False, 0)
                widgets[key] = ("entry", entry)

        def submit():
            answer: dict[str, Any] = {}
            for key, (kind, widget) in widgets.items():
                if kind == "multi":
                    vals = [c._value for c in widget if c.get_active()]
                    if vals:
                        answer[key] = vals
                elif kind == "combo":
                    val = widget.get_active_id() or widget.get_active_text() or ""
                    if val:
                        answer[key] = val
                elif kind == "bool":
                    answer[key] = bool(widget.get_active())
                else:
                    val = widget.get_text().strip()
                    if val:
                        answer[key] = val
            self.reply_form(approval, answer)

        btns.pack_start(self.button("Send answer", submit), False, False, 0)

    def reply_choice(self, approval: dict[str, Any], choice: str) -> None:
        if str(approval.get("id", "")).startswith("demo-"):
            self.footer.set_text("Demo card — not sent")
            return
        if choice == "always":
            if not self.confirm("Always allow this action?", "This saves a persistent allow rule on the agent side. Only do this if you trust this exact action."):
                return
        args = ["--reply-session", str(approval.get("session_id") or ""), "--reply-id", str(approval.get("id") or ""),
                "--reply-kind", str(approval.get("kind") or "permission"), "--reply-choice", choice]
        if approval.get("generation") is not None:
            args += ["--reply-generation", str(approval["generation"])]
        self._run_action(args)

    def reply_text(self, approval: dict[str, Any], text: str | None = None) -> None:
        if str(approval.get("id", "")).startswith("demo-"):
            self.footer.set_text("Demo card — not sent")
            return
        if text is None:
            text = self.prompt_text("Reply", str(approval.get("description") or "Reply explicitly"))
        if text is None:
            return
        if not str(text).strip():
            self.footer.set_text("Reply was empty — not sent")
            return
        args = ["--reply-session", str(approval.get("session_id") or ""), "--reply-id", str(approval.get("id") or ""),
                "--reply-kind", str(approval.get("kind") or "chat"), "--reply-choice", str(text)]
        if approval.get("generation") is not None:
            args += ["--reply-generation", str(approval["generation"])]
        self._run_action(args)

    def reply_form(self, approval: dict[str, Any], answer: dict[str, Any]) -> None:
        if str(approval.get("id", "")).startswith("demo-"):
            self.footer.set_text("Demo card — not sent")
            return
        if not answer:
            self.footer.set_text("No answer values — not sent")
            return
        args = ["--reply-session", str(approval.get("session_id") or ""), "--reply-id", str(approval.get("id") or ""),
                "--reply-kind", "form", "--reply-answer", json.dumps(answer, separators=(",", ":"))]
        self._run_action(args)

    def _run_action(self, args: list[str]) -> None:
        def worker():
            result = run_cli(*args, timeout=20.0)
            GLib.idle_add(self._action_done, result)
        self.footer.set_text("Sending…")
        threading.Thread(target=worker, daemon=True).start()

    def _action_done(self, result: dict[str, Any]) -> bool:
        ok = bool(result.get("ok"))
        msg = "Sent" if ok else f"Failed: {result.get('error','unknown')}"
        self.footer.set_text(msg[:200])
        self.refresh()
        return False

    # ---------- active / detail / settings ----------

    def build_active(self) -> None:
        busy = [r for r in self.rows if r.get("state") == "busy"]
        waiting = [r for r in self.rows if r.get("state") == "waiting"]
        idle = [r for r in self.rows if r.get("state") == "idle"]
        for title, items in [("Busy", busy), ("Waiting", waiting), ("Idle (recent)", idle[:8])]:
            sec = self.add_section(self.active_box, title, len(items))
            if not items:
                sec.pack_start(Gtk.Label(label="None", xalign=0), False, False, 0)
            for row in items[:20]:
                self.build_row(sec, row, compact=False, show_harness=True)

    def show_detail(self, row: dict[str, Any]) -> None:
        self.selected_row = row
        self.notebook.set_current_page(2)
        self.rebuild_all()

    def build_detail(self) -> None:
        row = self.selected_row
        sec = self.add_section(self.detail_box, "Session details")
        if not row:
            sec.pack_start(Gtk.Label(label="Select ⓘ on a session.", xalign=0), False, False, 0)
            return
        fields = [
            ("Title", row.get("title")),
            ("Current task (heuristic)", row.get("summary")),
            ("Harness", row.get("harness") or row.get("agent")),
            ("Agent", row.get("agent")),
            ("Kind", row.get("agent_kind")),
            ("State", row.get("state")),
            ("Age", age_text(row.get("age"))),
            ("Waiting", age_text(int(max(0, time.time()-row.get('wait_since')))) if row.get('state')=='waiting' and row.get('wait_since') else None),
            ("Last activity", time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(row.get('last_activity'))) if row.get('last_activity') else None),
            ("Context tokens", row.get("context_tokens")),
            ("CWD", row.get("cwd")),
            ("Source", row.get("source")),
            ("Key", row.get("key")),
            ("Error", row.get("error")),
        ]
        for k, v in fields:
            if v in (None, "", []):
                continue
            lbl = Gtk.Label(label=f"{k}: {v}", xalign=0)
            lbl.set_line_wrap(True)
            lbl.set_selectable(True)
            sec.pack_start(lbl, False, False, 0)

        tools = row.get("active_tools") or []
        if tools:
            sec.pack_start(Gtk.Label(label="Active tools:", xalign=0), False, False, 0)
            for t in tools:
                txt = f"- {t.get('name')} {t.get('detail','')}" + (" [dangerous]" if t.get("dangerous") else "")
                sec.pack_start(Gtk.Label(label=txt[:300], xalign=0), False, False, 0)

        actions = Gtk.Box(spacing=6)
        sec.pack_start(actions, False, False, 0)
        actions.pack_start(self.button("Focus", lambda r=row: self.focus_row(r)), False, False, 0)
        actions.pack_start(self.button("Copy JSON", lambda r=row: self.copy_json(r)), False, False, 0)

    def focus_row(self, row: dict[str, Any]) -> None:
        self.focus_target(row.get("focus"), row.get("title") or "session")

    def focus_target(self, target: Any, label: str) -> None:
        if not isinstance(target, dict):
            self.footer.set_text(f"No focus target for {label}")
            return
        cmd = focus_command(target, load_focus_map())
        if not cmd:
            try:
                live.audit_event("focus-blocked", ok=False, error="unsafe or unmapped target",
                                 target=describe_focus(target), label=str(label))
            except Exception:
                pass
            self.footer.set_text(f"Blocked unsafe/unmapped focus target: {describe_focus(target)}")
            return
        try:
            subprocess.Popen(cmd)
            try:
                live.audit_event("focus", ok=True, target=describe_focus(target), label=str(label))
            except Exception:
                pass
            self.footer.set_text(f"Opened {describe_focus(target)[:120]}")
        except Exception as exc:
            self.footer.set_text(f"Focus failed: {exc}"[:200])

    def copy_json(self, obj: Any) -> None:
        self.copy_text(json.dumps(obj, indent=2, ensure_ascii=False), "Copied JSON")

    def copy_text(self, text: str, msg: str = "Copied") -> None:
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(text, -1)
        clipboard.store()
        self.footer.set_text(msg)

    def ack_row(self, row: dict[str, Any]) -> None:
        # Local-only acknowledgement; does not answer any pending request.
        key = str(row.get('key') or '')
        if not key:
            return
        self.acked = getattr(self, 'acked', set())
        self.acked.add(key)
        try:
            live.audit_event('ack-local', session_id=str((row.get('extra') or {}).get('session_id') or ''), ok=True,
                             target=key, label=display_title(row.get('title')))
        except Exception:
            pass
        self.footer.set_text(f"Acknowledged locally: {display_title(row.get('title'))}"[:200])
        self.rebuild_all()

    def on_settings(self, _btn) -> None:
        dialog = Gtk.Dialog(title="Overseer Settings", transient_for=self, flags=0)
        dialog.add_buttons(Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE)
        box = dialog.get_content_area()
        box.set_border_width(10)
        box.set_spacing(8)

        toggles = [
            ("showSubagents", "Show subagent links"),
            ("chatQuestions", "Chat question cards (heuristic, extra reads)"),
            ("cardNotifications", "Desktop notifications for new decisions"),
            ("demoCards", "Show demo cards (UI only, never sent)"),
        ]
        checks = {}
        for key, label in toggles:
            cb = Gtk.CheckButton(label=label)
            cb.set_active(bool(self.settings.get(key)))
            box.add(cb)
            checks[key] = cb

        test_btn = Gtk.Button(label="Send test notification")
        def send_test(*_):
            if Notify is None:
                self.footer.set_text("Notifications unavailable (libnotify)")
                return
            try:
                Notify.Notification.new("Overseer test", "If you can read this, notifications work.", "dialog-information").show()
                self.footer.set_text("Test notification sent")
            except Exception as exc:
                self.footer.set_text(f"Notification failed: {exc}"[:200])
        test_btn.connect("clicked", send_test)
        box.add(test_btn)

        info = Gtk.Label(label=(
            "Safety: replies are explicit, re-checked before write, fail closed, and audited locally. "
            "Demo cards never hit real APIs. Agent text is untrusted."
        ), xalign=0)
        info.set_line_wrap(True)
        box.add(info)

        box.show_all()
        dialog.run()
        for key, _ in toggles:
            self.settings[key] = bool(checks[key].get_active())
        save_settings(self.settings)
        dialog.destroy()
        self.refresh()

    def confirm(self, title: str, message: str) -> bool:
        dialog = Gtk.MessageDialog(transient_for=self, flags=0, message_type=Gtk.MessageType.WARNING,
                                   buttons=Gtk.ButtonsType.YES_NO, text=title)
        dialog.format_secondary_text(message)
        res = dialog.run()
        dialog.destroy()
        return res == Gtk.ResponseType.YES

    def prompt_text(self, title: str, message: str) -> str | None:
        dialog = Gtk.MessageDialog(transient_for=self, flags=0, message_type=Gtk.MessageType.QUESTION,
                                   buttons=Gtk.ButtonsType.OK_CANCEL, text=title)
        dialog.format_secondary_text(message[:500])
        entry = Gtk.Entry()
        box = dialog.get_content_area()
        box.add(entry)
        box.show_all()
        res = dialog.run()
        text = entry.get_text()
        dialog.destroy()
        return text if res == Gtk.ResponseType.OK else None


def main() -> int:
    # Wayland/X11 both fine for GTK3; this is a simple local panel.
    panel = OverseerPanel()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
