"""ADR 0080: the console's deployment is done only after the founder's phone holds the authenticator secret. The scripts make an empty secret,
show its QR code from the running console and accept only the app's current code. No database is needed."""
from __future__ import annotations

import time
from pathlib import Path

from salesai.__main__ import _dispatch
from salesai.modules.auth import totp

ROOT = Path(__file__).resolve().parents[2]


def test_the_code_check_accepts_only_the_current_code(monkeypatch):
    secret = totp.new_secret()
    monkeypatch.setenv("FOUNDER_TOTP_SECRET", secret)
    good = totp.code_at(secret, int(time.time() // 30))
    assert _dispatch(["admin-enroll", "--check", good]) == 0
    assert _dispatch(["admin-enroll", "--check", "12345"]) == 1
    assert _dispatch(["admin-enroll", "--check", "000000" if good != "000000" else "111111"]) == 1
    monkeypatch.setenv("FOUNDER_TOTP_SECRET", "")
    assert _dispatch(["admin-enroll", "--check", good]) == 1


def test_show_prints_the_qr_and_key_and_needs_no_database(monkeypatch, capsys):
    secret = totp.new_secret()
    monkeypatch.setenv("FOUNDER_TOTP_SECRET", secret)
    monkeypatch.setenv("FOUNDER_EMAIL", "founder@chatdeal.example")
    monkeypatch.delenv("CONSOLE_DATABASE_URL", raising=False)
    assert _dispatch(["admin-enroll", "--show"]) == 0
    out = capsys.readouterr().out
    assert secret in out and "otpauth://totp/" in out


def test_both_start_scripts_finish_the_console_only_after_the_code_is_confirmed():
    ps = (ROOT / "scripts" / "stack.ps1").read_text(encoding="utf-8")
    assert "Initialize-AdminSecret" in ps and "Confirm-AdminMfa $base" in ps
    assert "admin-enroll --show" in ps and "admin-enroll --check" in ps and "DEPLOYMENT NOT DONE: [admin] the authenticator was not confirmed" in ps
    sh = (ROOT / "scripts" / "stack.sh").read_text(encoding="utf-8")
    assert "admin_mfa" in sh and "admin-enroll --check" in sh and "DEPLOYMENT NOT DONE: [admin] the authenticator was not confirmed" in sh
    assert "deploy/.admin-mfa-done" in (ROOT / ".gitignore").read_text(encoding="utf-8")
