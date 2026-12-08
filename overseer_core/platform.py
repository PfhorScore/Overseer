"""Small cross-platform helpers (paths, focus targets, local state).

No external network, no daemons. Used by both collectors and UI adapters.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def _xdg(env: str, default: str) -> Path:
    value = os.environ.get(env)
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / default


def state_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / ".local" / "state" / "overseer-menubar"
    return _xdg("XDG_STATE_HOME", ".local/state") / "overseer-menubar"


def config_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / ".config" / "overseer-menubar"
    return _xdg("XDG_CONFIG_HOME", ".config") / "overseer-menubar"


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass


def ensure_private_file(path: Path) -> None:
    try:
        path.chmod(0o600)
    except OSError:
        pass


def load_focus_map() -> Dict[str, Any]:
    path = config_dir() / "focus-map.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def is_safe_url(value: str) -> bool:
    return value.startswith(("http://", "https://", "hermes://"))


def focus_command(target: Dict[str, Any], focus_map: Optional[Dict[str, Any]] = None) -> List[str]:
    """Return a command argv to focus/open a target, or [] if unsupported/unsafe."""
    kind = str(target.get("kind") or "")
    value = str(target.get("value") or "")
    fmap = focus_map or {}
    bundle = str(target.get("bundle_id") or "")

    if kind == "url":
        if not is_safe_url(value):
            return []
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        return [opener, value]

    if kind == "app":
        # Linux: map macOS bundle IDs to desktop IDs/commands.
        if sys.platform != "darwin":
            b2c = fmap.get("bundle_to_command") or {}
            for key in (bundle, value):
                cmd = b2c.get(key)
                if isinstance(cmd, list) and cmd and all(isinstance(x, str) for x in cmd):
                    return cmd
                if isinstance(cmd, str) and cmd.strip():
                    return shlex.split(cmd)
            b2d = fmap.get("bundle_to_desktop") or {}
            for key in (bundle, value):
                desktops = b2d.get(key)
                if isinstance(desktops, str):
                    desktops = [desktops]
                if isinstance(desktops, list):
                    for desktop in desktops:
                        if isinstance(desktop, str) and desktop:
                            if shutil.which("gtk-launch"):
                                return ["gtk-launch", desktop]
                            if shutil.which("xdg-open"):
                                return ["xdg-open", desktop]
            # Generic fallback: try gtk-launch with value.
            if value and shutil.which("gtk-launch"):
                return ["gtk-launch", value]
            return []

        # macOS fallback: open -b <bundle>
        if bundle:
            return ["open", "-b", bundle]
        if value:
            return ["open", "-a", value]
        return []

    if kind == "tmux":
        # Safe-ish best effort: select pane/client; requires tmux binary.
        if not shutil.which("tmux"):
            return []
        # value may be "session:window.pane" or pane id.
        if value:
            return ["tmux", "switch-client", "-t", value]
        return []

    return []


def describe_focus(target: Dict[str, Any]) -> str:
    kind = target.get("kind")
    value = str(target.get("value") or "")
    if kind == "url":
        return value
    if kind == "app":
        return str(target.get("bundle_id") or value or "app")
    if kind == "tmux":
        return f"tmux:{value}"
    return str(kind or "unknown")
