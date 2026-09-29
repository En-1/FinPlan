"""Выгрузка по расписанию (окно 109): окно момента, ожидание батча, журнал, сигнал, сторож.

БД не нужна: пробы, часы и `sleep` подставляются, поэтому дедлайн проверяется без реального ожидания.
"""

from __future__ import annotations

import contextlib
import json
from datetime import datetime, time
from types import SimpleNamespace

import pytest

from src.capture import scheduled as s
from src.capture.model import CheckResult
from src.capture.readiness import Probe

D = datetime(2026, 9, 29)
WINDOW = s.SyncWindow(time(8, 0), time(9, 15))


# ── окно момента ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("moment", "status", "minutes"),
    [
        (D.replace(hour=8, minute=31, second=41), "within", 0),
        (D.replace(hour=8, minute=0), "within", 0),
        (D.replace(hour=9, minute=15), "within", 0),
        (D.replace(hour=7, minute=30), "early", 30),
        (D.replace(hour=11, minute=40), "late", 145),
    ],
)
def test_classify_moment(moment: datetime, status: str, minutes: int) -> None:
    d = s.classify_moment(moment, WINDOW)
    assert (d.status, d.minutes_outside) == (status, minutes)
    assert d.signal is (status != "within")


# ── ожидание прихода батча ───────────────────────────────────────────────────────────────────────


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def _probe_factory(arrive_after_calls: int):
    calls = {"n": 0}

    def probe(conn, tables, window_start):
        calls["n"] += 1
        arrived = calls["n"] > arrive_after_calls
        vint = {t.name: (D.replace(hour=8, minute=30) if arrived else None) for t in tables}
        return Probe(taken_at=D.replace(hour=8, minute=30), vintages=vint, row_counts={})

    return probe, calls


def test_waits_until_batch_arrives_not_a_fixed_time() -> None:
    clock = Clock()
    probe, calls = _probe_factory(arrive_after_calls=3)
    res = s.wait_for_batch_arrival(
        None, deadline_minutes=120, interval_seconds=60, sleep=clock.sleep,
        monotonic=clock.monotonic, probe=probe, server_now_fn=lambda c: D.replace(hour=7, minute=30),
    )
    assert res.arrived and res.probes == 4 and res.waited_seconds == 180
    assert res.day_start == D  # граница — начало серверных суток, а не подвижное окно
    assert calls["n"] == 4


def test_arrival_deadline_expires_and_names_pending_tables() -> None:
    clock = Clock()
    probe, _ = _probe_factory(arrive_after_calls=10**6)
    res = s.wait_for_batch_arrival(
        None, deadline_minutes=5, interval_seconds=60, sleep=clock.sleep,
        monotonic=clock.monotonic, probe=probe, server_now_fn=lambda c: D.replace(hour=7, minute=30),
    )
    assert not res.arrived and res.pending_tables and res.waited_seconds <= 5 * 60


# ── журнал ───────────────────────────────────────────────────────────────────────────────────────


def _meta(as_of: datetime):
    stability = CheckResult("stability", "passed", "", facts={
        "probes_taken": 3, "first_probe_at": "2026-09-29T08:33:00", "last_probe_at": "2026-09-29T08:35:00"})
    return SimpleNamespace(
        as_of=as_of, capture_id=41, grain="summary", as_of_source="max_non_rollbackable",
        readiness=SimpleNamespace(stability=stability),
    )


def _arrival() -> s.ArrivalResult:
    return s.ArrivalResult(True, 1500.0, 26, D.replace(hour=8, minute=33), (), D)


def test_journal_record_is_machine_readable_and_accumulates(tmp_path) -> None:
    path = tmp_path / "j" / "sync.jsonl"
    for day in (28, 29):
        rec = s.build_record(
            recorded_at=datetime(2026, 9, day, 8, 35), status="ok", arrival=_arrival(),
            window=WINDOW, meta=_meta(datetime(2026, 9, day, 8, 31, 41)), capture_exit_code=0,
        )
        s.append_record(path, rec)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and all(json.loads(x)["schema"] == 1 for x in lines)
    last = s.read_records(path)[-1]
    assert last["batch_closed_at"] == "2026-09-29T08:31:41"
    assert last["measured_by"]["stability"]["probes_taken"] == 3
    assert last["deviation"] == {"status": "within", "minutes_outside": 0}
    assert last["arrival"]["waited_seconds"] == 1500.0


# ── сигнал: прогон с подставленным отклонением ───────────────────────────────────────────────────


def _patch_run(monkeypatch, tmp_path, as_of: datetime, capture_rc: int = 0):
    import src.capture.store as store
    import src.config.settings as settings
    import src.db.connection as connection

    monkeypatch.setattr(connection, "get_connection", lambda *a, **k: contextlib.nullcontext(None))
    monkeypatch.setattr(settings, "load_mssql_settings", lambda: None)
    monkeypatch.setattr(settings, "load_retry_settings", lambda: None)
    monkeypatch.setattr(settings, "load_capture_dir", lambda: str(tmp_path))
    monkeypatch.setattr(s, "wait_for_batch_arrival", lambda *a, **k: _arrival())
    monkeypatch.setattr(s.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=capture_rc))
    monkeypatch.setattr(store, "LocalCaptureStore", lambda root: SimpleNamespace(latest=lambda g: _meta(as_of)))
    env = {
        "CAPTURE_DATE1": "2026-07-01", "CAPTURE_DATE2": "2026-08-01", "CAPTURE_DATE3": "2026-09-01",
        "CAPTURE_SHIPPING_END1": "2026-09-30", "CAPTURE_SHIPPING_END2": "2026-10-31",
        "FINPLAN_SYNC_JOURNAL": str(tmp_path / "j.jsonl"),
    }
    return env


def test_moment_inside_window_is_silent(monkeypatch, tmp_path) -> None:
    env = _patch_run(monkeypatch, tmp_path, D.replace(hour=8, minute=31))
    assert s.run(env) == 0
    assert s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]["status"] == "ok"


def test_moment_outside_window_signals_and_journals(monkeypatch, tmp_path, capsys) -> None:
    env = _patch_run(monkeypatch, tmp_path, D.replace(hour=11, minute=40))  # подставленное отклонение
    assert s.run(env) == s.EXIT_MOMENT_SIGNAL
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["status"] == "moment_signal" and rec["deviation"]["status"] == "late"
    assert "СИГНАЛ" in capsys.readouterr().err


def test_capture_failure_is_journaled_and_code_passed_through(monkeypatch, tmp_path) -> None:
    env = _patch_run(monkeypatch, tmp_path, D.replace(hour=8, minute=31), capture_rc=17)
    assert s.run(env) == 17
    assert s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]["status"] == "capture_failed"


def test_not_arrived_exits_17_without_capture(monkeypatch, tmp_path) -> None:
    env = _patch_run(monkeypatch, tmp_path, D)
    failed = s.ArrivalResult(False, 7200.0, 120, D.replace(hour=9, minute=30), ("T",), D)
    monkeypatch.setattr(s, "wait_for_batch_arrival", lambda *a, **k: failed)
    monkeypatch.setattr(s.subprocess, "run", lambda *a, **k: pytest.fail("захват не должен стартовать"))
    assert s.run(env) == s.EXIT_NOT_ARRIVED
    assert s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]["status"] == "not_arrived"


def test_capture_argv_fails_before_run_without_period_vars() -> None:
    with pytest.raises(SystemExit, match="CAPTURE_DATE1"):
        s.capture_argv({})


# ── сторож ───────────────────────────────────────────────────────────────────────────────────────

OK_LIVE = CheckResult("propagation", "passed", "")
OK_LAG = {"limit_hours": 24.0, "over_limit": [], "pairs_checked": 4}


def _records(last: datetime) -> list[dict]:
    return [{"recorded_at": last.isoformat(), "run_date": last.date().isoformat(), "status": "ok",
             "as_of": last.isoformat()}]


def test_watchdog_green_when_schedule_ran_recently() -> None:
    v = s.evaluate_watchdog(_records(D.replace(hour=8, minute=35)), D.replace(hour=12),
                            liveness=OK_LIVE, lag=OK_LAG)
    assert not v.red


def test_watchdog_turns_red_when_schedule_did_not_run_for_n_hours() -> None:
    # подмена «расписание не ходило 48 часов»: журнал тот же, «сейчас» уехало вперёд
    v = s.evaluate_watchdog(_records(D.replace(hour=8, minute=35)), D.replace(day=1, month=10, hour=8),
                            liveness=OK_LIVE, lag=OK_LAG)
    assert v.red
    assert {c.name for c in v.checks if c.status == "failed"} == {"schedule_alive", "fresh_success"}


def test_watchdog_red_on_empty_journal_not_silent_green() -> None:
    assert s.evaluate_watchdog([], D, liveness=OK_LIVE, lag=OK_LAG).red


def test_watchdog_red_on_dead_liveness_and_on_overdue_lag() -> None:
    recs = _records(D.replace(hour=8, minute=35))
    dead = CheckResult("propagation", "failed", "0 из 20")
    assert s.evaluate_watchdog(recs, D.replace(hour=12), liveness=dead, lag=OK_LAG).red
    lag = {"limit_hours": 24.0, "over_limit": [{"document": "X"}], "pairs_checked": 4}
    assert s.evaluate_watchdog(recs, D.replace(hour=12), liveness=OK_LIVE, lag=lag).red


def test_watchdog_red_when_only_failures_recorded_recently() -> None:
    recs = [{"recorded_at": D.replace(hour=9).isoformat(), "run_date": D.date().isoformat(), "status": "not_arrived"}]
    v = s.evaluate_watchdog(recs, D.replace(hour=12), liveness=OK_LIVE, lag=OK_LAG)
    assert v.red and [c.name for c in v.checks if c.status == "failed"] == ["fresh_success"]


def test_watchdog_red_at_noon_when_only_yesterday_ran() -> None:
    # вчерашний прогон в 08:35 к 12:00 сегодня старше 27 ч: допуск «в часах» это пропускал (ревью 109, S1)
    yesterday = _records(datetime(2026, 9, 28, 8, 35))
    v = s.evaluate_watchdog(yesterday, D.replace(hour=12), liveness=OK_LIVE, lag=OK_LAG)
    assert v.red and {c.name for c in v.checks if c.status == "failed"} == {"schedule_alive", "fresh_success"}


def test_non_batch_as_of_source_does_not_signal() -> None:
    meta = _meta(D.replace(hour=23, minute=0))
    meta.as_of_source = "latest"
    rec = s.build_record(recorded_at=D, status="ok", arrival=_arrival(), window=WINDOW, meta=meta)
    assert rec["batch_closed_at"] is None and rec["deviation"]["status"] == "not_applicable"


def test_capture_argv_flags_exist_in_real_cli() -> None:
    from click.testing import CliRunner

    from src.cli import cli

    env = {"CAPTURE_DATE1": "a", "CAPTURE_DATE2": "b", "CAPTURE_DATE3": "c",
           "CAPTURE_SHIPPING_END1": "d", "CAPTURE_SHIPPING_END2": "e", "CAPTURE_PUBLISH": "1"}
    flags = {x for x in s.capture_argv(env) if x.startswith("--")}
    help_text = CliRunner().invoke(cli, ["capture", "--help"]).output
    assert flags and all(f in help_text for f in flags)
