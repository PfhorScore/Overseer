"""Tests for overseer_core.live reply validation logic."""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from overseer_core import live


def test_reply_validates_choice():
    """Invalid choice should fail without side effects."""
    result = live.reply("sid", "rid", "invalid")
    assert result["ok"] is False
    assert "invalid arguments" in result["error"]


def test_reply_valid_choices():
    """Valid choices should pass validation (but fail on missing session)."""
    for choice in ("once", "always", "reject"):
        result = live.reply("sid", "rid", choice)
        assert result["ok"] is False  # fails because session doesn't exist
        assert "invalid arguments" not in result["error"]


def test_reply_requires_session_and_request():
    """Empty session or request ID should fail."""
    assert live.reply("", "rid", "once")["ok"] is False
    assert live.reply("sid", "", "once")["ok"] is False


def test_form_reply_requires_session_and_form():
    """Empty session or form ID should fail."""
    assert live.answer_form("", "fid", {"key": "val"})["ok"] is False
    assert live.answer_form("sid", "", {"key": "val"})["ok"] is False


def test_prompt_reply_requires_session_and_text():
    """Empty session or prompt text should fail."""
    assert live.answer_chat("", "mid", "hello")["ok"] is False
    assert live.answer_chat("sid", "mid", "")["ok"] is False


def test_audit_path_permissions():
    """Audit log directory should be created with 0700, file with 0600."""
    import tempfile
    import stat

    with tempfile.TemporaryDirectory() as tmpdir:
        audit_file = os.path.join(tmpdir, "test_audit.jsonl")
        # Monkey-patch the audit path
        original_audit_path = live.AUDIT_PATH
        try:
            live.AUDIT_PATH = audit_file
            # Trigger audit write by attempting a reply (will fail but writes audit)
            live.reply("test", "test", "once")
        finally:
            live.AUDIT_PATH = original_audit_path

        # Check permissions
        file_stat = os.stat(audit_file)
        assert stat.S_IMODE(file_stat.st_mode) == 0o600, f"Expected 0600, got {oct(stat.S_IMODE(file_stat.st_mode))}"
        dir_stat = os.stat(tmpdir)
        assert stat.S_IMODE(dir_stat.st_mode) & 0o777 == 0o700, f"Expected 0700, got {oct(stat.S_IMODE(dir_stat.st_mode))}"


if __name__ == "__main__":
    test_reply_validates_choice()
    test_reply_valid_choices()
    test_reply_requires_session_and_request()
    test_form_reply_requires_session_and_form()
    test_prompt_reply_requires_session_and_text()
    test_audit_path_permissions()
    print("All tests passed!")