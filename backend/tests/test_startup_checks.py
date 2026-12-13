"""ADR 0071: each container checks what it depends on before it starts, and never runs half-working."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import salesai.doctor as doctor
from salesai.__main__ import _startup_checks
from salesai.doctor import Check


def _with(monkeypatch, *checks: Check) -> None:
    async def fake(s):
        return list(checks)
    monkeypatch.setattr(doctor, "verify", fake)


async def test_a_failed_check_stops_the_container_before_it_serves(monkeypatch, capsys):
    _with(monkeypatch, Check("database", "ok", "connected"), Check("pictures", "fail", "S3 refused the keys", "check the keys"))
    with pytest.raises(SystemExit) as e:
        await _startup_checks(SimpleNamespace(startup_checks=True), "api")
    assert e.value.code == 1
    assert "S3 refused the keys" in capsys.readouterr().out          # the container's own log says what to fix


async def test_all_checks_passing_lets_it_start(monkeypatch):
    _with(monkeypatch, Check("database", "ok", "connected"), Check("picture reading", "skip", "off"))
    await _startup_checks(SimpleNamespace(startup_checks=True), "worker")


async def test_the_checks_can_be_turned_off_only_by_setting(monkeypatch):
    _with(monkeypatch, Check("model", "fail", "no key"))
    await _startup_checks(SimpleNamespace(startup_checks=False), "worker")
