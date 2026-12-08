import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from overseer_core import platform


def test_is_safe_url():
    assert platform.is_safe_url("https://example.com")
    assert platform.is_safe_url("http://127.0.0.1:8080")
    assert platform.is_safe_url("hermes://open/abc")
    assert not platform.is_safe_url("file:///etc/passwd")
    assert not platform.is_safe_url("javascript:alert(1)")
    assert not platform.is_safe_url("")


def test_focus_command_blocks_unsafe_url():
    assert platform.focus_command({"kind": "url", "value": "file:///tmp/x"}) == []
    assert platform.focus_command({"kind": "url", "value": "javascript:1"}) == []


def test_focus_command_http_linux():
    old = sys.platform
    try:
        sys.platform = "linux"
        cmd = platform.focus_command({"kind": "url", "value": "https://example.com"})
        assert cmd[:2] == ["xdg-open", "https://example.com"]
    finally:
        sys.platform = old


def test_focus_command_app_mapping():
    old = sys.platform
    try:
        sys.platform = "linux"
        fmap = {"bundle_to_command": {"ai.opencode.desktop": ["gtk-launch", "opencode.desktop"]}}
        cmd = platform.focus_command({"kind": "app", "bundle_id": "ai.opencode.desktop", "value": "x"}, fmap)
        assert cmd == ["gtk-launch", "opencode.desktop"]
    finally:
        sys.platform = old


def test_state_dir_xdg(monkeypatch):
    old = sys.platform
    try:
        sys.platform = "linux"
        monkeypatch.setenv("XDG_STATE_HOME", "/tmp/xdg-state")
        assert str(platform.state_dir()) == "/tmp/xdg-state/overseer-menubar"
    finally:
        sys.platform = old


if __name__ == "__main__":
    test_is_safe_url()
    test_focus_command_blocks_unsafe_url()
    test_focus_command_http_linux()
    test_focus_command_app_mapping()
    print("ok")
