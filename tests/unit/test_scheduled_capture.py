"""Выгрузка по расписанию (окна 109–120): правило дат периода, окно момента, ожидание батча,
журнал, сигнал, сторож (истина — регистр, вариант А), чтение GET /batches.

БД не нужна: пробы, часы и `sleep` подставляются, поэтому дедлайн проверяется без реального ожидания.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import httpx
import pytest

from src.capture import scheduled as s
from src.capture import train_grains
from src.capture.model import CheckResult, ReadinessVerdict
from src.capture.readiness import Probe
from src.models.freshness import AsOfDecision, SourceFreshness

D = datetime(2026, 9, 29)
WINDOW = s.SyncWindow(time(8, 0), time(9, 15))


# ── правило дат периода (окно 120, №13): эталон measurement-115.md п. 5 ──────────────────────────


@pytest.mark.parametrize(
    ("run_day", "expected"),
    [
        # Эталон: параметры выборки владельца на 30.09 совпали с правилом по всем шести точкам.
        (date(2026, 9, 30), (date(2026, 7, 1), date(2026, 8, 1), date(2026, 9, 1),
                             date(2026, 6, 20), date(2026, 11, 1), date(2026, 9, 30))),
        # Переход года: январь → мес−2 = ноябрь ПРОШЛОГО года.
        (date(2026, 1, 15), (date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1),
                             date(2025, 10, 20), date(2026, 3, 1), date(2026, 1, 15))),
        # 31-е число месяца прогона: date1..3 — первые числа, «31-е» не создаёт неоднозначности.
        (date(2027, 1, 31), (date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1),
                             date(2026, 10, 20), date(2027, 3, 1), date(2027, 1, 31))),
        # Февраль: и «мес−2 назад» через февраль, и «мес+2 вперёд» из февраля — календарные месяцы.
        (date(2027, 2, 28), (date(2026, 12, 1), date(2027, 1, 1), date(2027, 2, 1),
                             date(2026, 11, 20), date(2027, 4, 1), date(2027, 2, 28))),
        # Прогон 1-го числа: текущий месяц уже наступил, date3 = 1-е текущего.
        (date(2026, 11, 1), (date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1),
                             date(2026, 8, 20), date(2027, 1, 1), date(2026, 11, 1))),
        # Декабрь: shipping_end2 = date3+2мес уходит в следующий год.
        (date(2026, 12, 15), (date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1),
                              date(2026, 9, 20), date(2027, 2, 1), date(2026, 12, 15))),
    ],
)
def test_derive_period_matches_owner_reference(run_day: date, expected: tuple) -> None:
    p = s.derive_period(run_day)
    assert (p.date1, p.date2, p.date3, p.shipping_end1, p.shipping_end2, p.today) == expected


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


def test_deviation_not_applicable_does_not_signal() -> None:
    """`not_applicable` (момент не от батча) — не сигнал: окно к такому as_of неприменимо (109 кр. 2)."""
    assert s.Deviation("not_applicable", 0).signal is False


def test_default_window_follows_the_measured_batch_close(monkeypatch) -> None:
    """Дефолт окна наблюдения — по замеренному закрытию батча, а не по наблюдениям лета (окно 138).

    Ночной батч 1С→BI закрывается ~06:00 МСК (часы BI-сервера = UTC+3): сдвиг с 07:00 зафиксирован
    поездом 11.11 — регистровый факт: батч 39, as_of 06:00:14, early 119 мин против старой границы 08:00.
    без сигнала; верх — прежний `09:15` (поздние закрытия 09:02 наблюдались, запас сохранён).
    """
    monkeypatch.delenv("SYNC_WINDOW_FROM", raising=False)
    monkeypatch.delenv("SYNC_WINDOW_TO", raising=False)
    assert (s.DEFAULT_WINDOW_FROM, s.DEFAULT_WINDOW_TO) == (time(6, 0), time(9, 15))
    window = s.load_sync_window()
    assert (window.start, window.end) == (time(6, 0), time(9, 15)), (
        "env не задан — обязана работать измеренная норма, а не летние наблюдения 08:09…09:02"
    )
    verdict = s.classify_moment(datetime(2026, 11, 11, 6, 0, 14), window)
    assert verdict.status == "within" and not verdict.signal, (
        "as_of 06:00:14 батча 39 поезда 11.11 обязан быть ВНУТРИ окна — иначе каждый ранний батч даёт ложный сигнал"
    )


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


# ── ось ожидания: касание для upsert-агрегатов, вставка для снимков (FR-032w, окно 137) ─────────


class _Row:
    """Строка ответа пробы: `MAX` оси и число строк в окне."""

    def __init__(self, vintage, rows_recent) -> None:
        self.vintage = vintage
        self.rows_recent = rows_recent


DAY137 = datetime(2026, 11, 10)
TOUCH_TODAY = datetime(2026, 11, 10, 4, 27, 35)  # касание upsert-агрегата сегодня (вставка — 14.10)
SNAP_TODAY = datetime(2026, 11, 10, 8, 30)


def _real_probe_on_fake_db(monkeypatch, snap: dict) -> list[str]:
    """Реальный `take_probe` на фейковой БД: upsert-агрегаты живы по касанию, снимки — по фазе.

    «Вчерашний vintage» кодируется ответом мока, а не параметром: у upsert-агрегата запрос идёт по
    оси касания и возвращает сегодняшнее касание при старой вставке; у снимка в фазе ожидания фильтр
    оси вставки пуст и MAX = NULL — ровно то, что вернул бы сервер при vintage=вчера.
    """
    queries: list[str] = []

    def fake_fetch_all(_conn, query, params=()):
        queries.append(query)
        if "COALESCE" in query:
            return [_Row(TOUCH_TODAY, 418_325)]
        return [_Row(SNAP_TODAY, 50_838) if snap["arrived"] else _Row(None, 0)]

    monkeypatch.setattr("src.capture.readiness.fetch_all", fake_fetch_all)
    monkeypatch.setattr("src.capture.readiness.server_now", lambda _c: DAY137.replace(hour=7, minute=30))
    monkeypatch.setattr("src.capture.readiness.soft_delete_tables", lambda _c: frozenset())
    return queries


def test_upsert_aggregate_arrives_by_touch_snapshot_by_insert(monkeypatch) -> None:
    """«Батч пришёл» меряется осью класса источника — той же, что и `as_of` (FR-032w).

    Upsert-агрегаты «вчерашние по вставке, сегодняшние по касанию» не ждут; снимок ждёт, пока его
    батч не вставлен, и приходит со вставкой. До правки тот же сценарий висел на upsert-агрегате
    вечно: поезд 10.11 не создал батч 39 именно из-за оси вставки в ожидании.
    """
    snap = {"arrived": False}
    queries = _real_probe_on_fake_db(monkeypatch, snap)
    clock = Clock()

    def sleep_and_insert_snapshot(seconds: float) -> None:
        clock.sleep(seconds)
        snap["arrived"] = True  # между пробами батч снимка вставился

    res = s.wait_for_batch_arrival(
        None, deadline_minutes=120, interval_seconds=60, sleep=sleep_and_insert_snapshot,
        monotonic=clock.monotonic,
        server_now_fn=lambda c: DAY137.replace(hour=7, minute=30),
    )  # probe — реальный take_probe по умолчанию
    assert res.arrived and res.probes == 2, "первая проба ждёт снимок, вторая — пришла"
    assert res.day_start == DAY137
    assert any("COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted) >= ?" in q for q in queries), (
        "проба upsert-агрегата обязана идти по оси касания"
    )


def test_snapshot_yesterday_waits_and_live_upserts_stay_out_of_pending(monkeypatch) -> None:
    """Снимок со вчерашним vintage ждёт и назван в pending; upsert-агрегаты с живым касанием — нет."""
    queries = _real_probe_on_fake_db(monkeypatch, {"arrived": False})
    clock = Clock()
    res = s.wait_for_batch_arrival(
        None, deadline_minutes=1, interval_seconds=60, sleep=clock.sleep,
        monotonic=clock.monotonic,
        server_now_fn=lambda c: DAY137.replace(hour=7, minute=30),
    )
    assert not res.arrived
    upserts = {t.name for t in s.non_rollbackable_tables() if t.load_mode == "upsert_aggregate"}
    snapshots = {t.name for t in s.non_rollbackable_tables() if t.load_mode == "snapshot"}
    assert set(res.pending_tables) == snapshots, "ждут только снимки со вчерашним vintage"
    assert not set(res.pending_tables) & upserts, (
        "upsert-агрегат с живым касанием обязан считаться пришедшим"
    )
    assert any("COALESCE(AdmUpdated, AdmUpdatedEx, AdmInserted) >= ?" in q for q in queries)


# ── журнал ───────────────────────────────────────────────────────────────────────────────────────


def _meta(as_of: datetime, grain: str = "summary"):
    stability = CheckResult("stability", "passed", "", facts={
        "probes_taken": 3, "first_probe_at": "2026-09-29T08:33:00", "last_probe_at": "2026-09-29T08:35:00"})
    return SimpleNamespace(
        as_of=as_of, capture_id=41, grain=grain, as_of_source="max_non_rollbackable",
        readiness=SimpleNamespace(stability=stability),
    )


def _passed_verdict() -> ReadinessVerdict:
    """Вердикт поезда для подстановки: РЕАЛЬНАЯ модель — бандл сериализуется по-настоящему."""
    return ReadinessVerdict(
        stability=CheckResult("stability", "passed", "две одинаковые пробы подряд",
                              facts={"probes_taken": 2}),
        propagation=CheckResult("propagation", "passed", "все таблицы доехали"),
        thresholds=CheckResult("thresholds", "passed", "as_of в пределах порогов"),
        decided_at=D.replace(hour=8, minute=35),
    )


def _decision(as_of: datetime) -> AsOfDecision:
    """Решение поезда для подстановки: реальная форма (бандл несёт as_of поезда)."""
    measured = as_of + timedelta(minutes=5)
    freshness = (
        SourceFreshness("Документы.План", "fact", as_of, measured, ("B1",), True, "incremental"),
    )
    return AsOfDecision("strict", as_of, "max_non_rollbackable", measured, freshness)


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


def _patch_run(monkeypatch, tmp_path, as_of: datetime, capture_rc: int = 0,
               verdict: ReadinessVerdict | None = None, clock: Clock | None = None):
    """Подмена окружения `run` (М2): вердикт поезда, сабпроцессы, стор.

    Возвращает `(env, calls)`: `calls["readiness"]` — аргументы вызовов `check_readiness` ПОЕЗДОМ,
    `calls["argv"]` — argv каждого сабпроцесса. `clock` — монотонные часы шагов (`time` внутри
    `scheduled` подменяется): каждый сабпроцесс «длится» 600 с, чтобы `recorded_at` шагов был
    различим (FR-009). Без часов шаги мгновенны, и моменты записей сливаются.
    """
    import src.capture.service as service
    import src.capture.store as store
    import src.config.settings as settings
    import src.db.connection as connection

    monkeypatch.setattr(connection, "get_connection", lambda *a, **k: contextlib.nullcontext(None))
    monkeypatch.setattr(settings, "load_mssql_settings", lambda: None)
    monkeypatch.setattr(settings, "load_retry_settings", lambda: None)
    monkeypatch.setattr(settings, "load_capture_dir", lambda: str(tmp_path))
    monkeypatch.setattr(s, "wait_for_batch_arrival", lambda *a, **k: _arrival())
    if clock is not None:
        monkeypatch.setattr(s, "time", SimpleNamespace(monotonic=clock.monotonic))
    calls: dict[str, list] = {"readiness": [], "argv": []}

    class FakePopen:
        """Зерно-сабпроцесс движка (М3): argv пишется в `calls`, rc известен сразу — первый
        `poll` завершает зерно и (при часах) «длится» 600 с, чтобы `recorded_at` шагов был
        различим (FR-009). Часы фикстуры прыгают скачками, поэтому таймаут зерна в env выключен."""

        def __init__(self, argv, stdout=None, stderr=None, **kwargs):
            calls["argv"].append(list(argv))
            self._rc: int | None = None

        def poll(self):
            if self._rc is None:
                if clock is not None:
                    clock.t += 600.0
                self._rc = capture_rc
            return self._rc

        def kill(self) -> None:
            self._rc = 1

    monkeypatch.setattr(train_grains.subprocess, "Popen", FakePopen)
    if clock is not None:
        # Движок меряет длительности и таймауты своими монотонными часами — те же, что у
        # `step_now` поезда: одна шкала (якорь М2), `sleep` не ждёт по-настоящему.
        monkeypatch.setattr(
            train_grains, "time", SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep)
        )

    def fake_check_readiness(conn, probe_settings, thresholds, period_end=None):
        calls["readiness"].append({"period_end": period_end})
        return verdict or _passed_verdict(), _decision(as_of), ()

    monkeypatch.setattr(service, "check_readiness", fake_check_readiness)
    # Версии каталога в порядке чтения: «до захвата» → None (новая), «после» → метаверсия.
    # Тесты идемпотентного повтора подменяют стор поверх через `_patch_run_with_versions`.
    versions: list = [None, _meta(as_of)]
    monkeypatch.setattr(store, "LocalCaptureStore", lambda root: SimpleNamespace(
        latest=lambda g: versions.pop(0)
    ))
    env = {
        "FINPLAN_SYNC_JOURNAL": str(tmp_path / "j.jsonl"),
        # Бандл поезда — в tmp, а не в `out/` репозитория: тест не оставляет артефактов.
        "FINPLAN_READINESS_BUNDLE": str(tmp_path / "readiness-bundle.json"),
        # По-зёрнные журналы — в tmp; таймаут зерна выключен (часы фикстуры прыгают по 600 с).
        "FINPLAN_GRAIN_LOG_DIR": str(tmp_path / "grain-logs"),
        "TRAIN_GRAIN_TIMEOUT_MINUTES": "0",
    }
    return env, calls


def _patch_three_grain_versions(monkeypatch, as_of: datetime) -> None:
    """Стор успешного трёхзёрнового поезда: «до» основного → None, «после» → метаверсии ПО
    ГРЕЙНУ (М3: чтения идут в порядке завершения зерён — поп-список был бы порядко-зависим)."""
    import src.capture.store as store

    after = {
        "summary": _meta(as_of),
        "balances": _meta(as_of, "balances"),
        "sales": _meta(as_of, "sales"),
    }
    reads = {"summary": 0}

    def latest(grain):
        if grain == "summary":
            reads["summary"] += 1
            if reads["summary"] == 1:  # чтение «до» — до старта зерён
                return None
        return after[grain]

    monkeypatch.setattr(store, "LocalCaptureStore", lambda root: SimpleNamespace(latest=latest))


def _patch_run_with_versions(monkeypatch, tmp_path, as_of: datetime, before, after):
    """`_patch_run` с явными версиями ДО и ПОСЛЕ захвата (тесты `version_is_new`, `meta is None`)."""
    import src.capture.store as store

    env, _calls = _patch_run(monkeypatch, tmp_path, as_of)  # базовые подмены + дефолтный стор
    versions: list = [before, after]  # замыкается один раз, читается по вызову
    monkeypatch.setattr(store, "LocalCaptureStore", lambda root: SimpleNamespace(
        latest=lambda g: versions.pop(0)
    ))
    return env


def test_moment_inside_window_is_silent(monkeypatch, tmp_path) -> None:
    env, _calls = _patch_run(monkeypatch, tmp_path, D.replace(hour=8, minute=31))
    assert s.run(env) == 0
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["status"] == "ok" and rec["version_is_new"] is True


def test_moment_outside_window_signals_and_journals(monkeypatch, tmp_path, capsys) -> None:
    env, _calls = _patch_run(monkeypatch, tmp_path, D.replace(hour=11, minute=40))  # подставленное отклонение
    assert s.run(env) == s.EXIT_MOMENT_SIGNAL
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["status"] == "moment_signal" and rec["deviation"]["status"] == "late"
    assert "СИГНАЛ" in capsys.readouterr().err


def test_capture_failure_is_journaled_and_code_passed_through(monkeypatch, tmp_path) -> None:
    env, _calls = _patch_run(monkeypatch, tmp_path, D.replace(hour=8, minute=31), capture_rc=17)
    assert s.run(env) == 17
    assert s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]["status"] == "capture_failed"


def test_not_arrived_exits_17_without_capture(monkeypatch, tmp_path) -> None:
    env, _calls = _patch_run(monkeypatch, tmp_path, D)
    failed = s.ArrivalResult(False, 7200.0, 120, D.replace(hour=9, minute=30), ("T",), D)
    monkeypatch.setattr(s, "wait_for_batch_arrival", lambda *a, **k: failed)
    monkeypatch.setattr(train_grains.subprocess, "Popen", lambda *a, **k: pytest.fail("захват не должен стартовать"))
    assert s.run(env) == s.EXIT_NOT_ARRIVED
    assert s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]["status"] == "not_arrived"


def test_no_version_after_success_journals_real_rc_and_reason(monkeypatch, tmp_path) -> None:
    """`meta is None` при rc=0: журнал носит РЕАЛЬНЫЙ код (0, не выдуманную 1) и поле причины."""
    env = _patch_run_with_versions(monkeypatch, tmp_path, D.replace(hour=8, minute=31), before=None, after=None)
    assert s.run(env) == 1
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["status"] == "capture_failed" and rec["capture_exit_code"] == 0
    assert rec["reason"] == "capture_ok_no_version_in_store"


def test_broken_store_before_run_is_journaled_not_crashed(monkeypatch, tmp_path) -> None:
    """Битая метаверсия в каталоге не роняет прогон ДО записи журнала (нит ревью 109, круг 2)."""
    import src.capture.store as store

    env, _calls = _patch_run(monkeypatch, tmp_path, D.replace(hour=8, minute=31))
    calls = {"n": 0}

    def latest(grain):
        calls["n"] += 1
        if calls["n"] == 1:  # чтение «до» захвата
            raise RuntimeError("битая метаверсия")
        return _meta(D.replace(hour=8, minute=31))

    monkeypatch.setattr(store, "LocalCaptureStore", lambda root: SimpleNamespace(latest=latest))
    assert s.run(env) == 0
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["status"] == "ok" and rec["version_is_new"] is True
    assert "store_read_error" in rec["reason"]


def test_idempotent_rerun_marks_version_not_new(monkeypatch, tmp_path) -> None:
    """Повтор с уже существующей версией (UNIQUE(as_of, grain)) не выдаёт её за новую."""
    same = _meta(D.replace(hour=8, minute=31))
    env = _patch_run_with_versions(monkeypatch, tmp_path, D.replace(hour=8, minute=31), before=same, after=same)
    assert s.run(env) == 0
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["version_is_new"] is False


def test_not_applicable_as_of_source_never_signals(monkeypatch, tmp_path, capsys) -> None:
    """Момент не от батча (`latest`) вне окна НЕ даёт код 30 — окно к нему неприменимо (109 кр. 2)."""
    as_of = D.replace(hour=23, minute=0)
    meta = _meta(as_of)
    meta.as_of_source = "latest"
    env = _patch_run_with_versions(monkeypatch, tmp_path, as_of, before=None, after=meta)
    assert s.run(env) == 0
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["status"] == "ok" and rec["deviation"]["status"] == "not_applicable"
    assert "СИГНАЛ" not in capsys.readouterr().err


# ── публикация: умолчания CAPTURE_PUBLISH (окно 120, S6) ────────────────────────────────────────


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, False),                                        # ручной прогон: не публиковать
        ({"CI_PIPELINE_SOURCE": "schedule"}, True),         # регулярный: публиковать (вариант А)
        ({"CI_PIPELINE_SOURCE": "push"}, False),
        ({"CI_PIPELINE_SOURCE": "schedule", "CAPTURE_PUBLISH": "0"}, False),  # явное перекрывает
        ({"CI_PIPELINE_SOURCE": "push", "CAPTURE_PUBLISH": "1"}, True),
    ],
)
def test_publish_default_by_pipeline_source(env: dict, expected: bool) -> None:
    assert s._resolve_publish(env) is expected


def test_scheduled_run_requires_service_settings_before_waiting(monkeypatch, tmp_path) -> None:
    """Schedule-прогон без FINPLAN_SERVICE_* падает ДО ожидания батча (правило окна 109 для S6)."""
    import src.config.settings as settings

    def _boom():
        raise RuntimeError("FINPLAN_SERVICE_URL не задан")

    monkeypatch.setattr(settings, "load_publisher_settings", _boom)
    env = {"CI_PIPELINE_SOURCE": "schedule", "FINPLAN_SYNC_JOURNAL": str(tmp_path / "j.jsonl")}
    monkeypatch.setattr(s, "wait_for_batch_arrival", lambda *a, **k: pytest.fail("не дошло до ожидания"))
    with pytest.raises(RuntimeError, match="FINPLAN_SERVICE_URL"):
        s.run(env)


def test_capture_argv_carries_derived_period_and_publish() -> None:
    argv = s.capture_argv(s.derive_period(date(2026, 9, 30)), grain="summary", publish=True)
    assert argv[4:10] == ["--date1", "2026-07-01", "--date2", "2026-08-01", "--date3", "2026-09-01"]
    assert "--today" in argv and argv[argv.index("--today") + 1] == "2026-09-30"
    assert argv[argv.index("--shipping-end1") + 1] == "2026-06-20"
    assert argv[argv.index("--shipping-end2") + 1] == "2026-11-01"
    assert argv[-1] == "--publish"
    assert s.capture_argv(s.derive_period(date(2026, 9, 30)), grain="summary", publish=False)[-1] != "--publish"


def test_capture_argv_flags_exist_in_real_cli() -> None:
    from click.testing import CliRunner

    from src.cli import cli

    flags = {x for x in s.capture_argv(s.derive_period(date(2026, 9, 30)), grain="summary", publish=True)
             if x.startswith("--")}
    help_text = CliRunner().invoke(cli, ["capture", "--help"]).output
    assert flags and all(f in help_text for f in flags)


# ── единый readiness поезда (М2, фича 009: specs/009-unified-train-readiness) ────────────────────


def test_capture_argv_flags_carry_readiness_bundle_symmetrically() -> None:
    """(М2) `--readiness` дописывается тремя билдерами одинаково — симметрия зерён поезда."""
    for argv in (
        s.capture_argv(s.derive_period(date(2026, 9, 30)), grain="summary",
                       publish=False, readiness_path="out/readiness-bundle.json"),
        s.balances_capture_argv(publish=False, readiness_path="out/readiness-bundle.json"),
        s.sales_capture_argv(publish=False, readiness_path="out/readiness-bundle.json"),
    ):
        assert argv[argv.index("--readiness") + 1] == "out/readiness-bundle.json", argv


def test_train_computes_readiness_exactly_once(monkeypatch, tmp_path) -> None:
    """(М2) Вердикт считается ОДИН раз на поезд (сегодня — три, 18:12 суммарно); период — основной."""
    as_of = D.replace(hour=8, minute=31)
    env, calls = _patch_run(monkeypatch, tmp_path, as_of)
    env.update(BALANCES_CAPTURE="1", SALES_CAPTURE="1")
    _patch_three_grain_versions(monkeypatch, as_of)
    assert s.run(env) == 0
    assert len(calls["readiness"]) == 1, (
        "готовность обязана считаться один раз на поезд, а не по разу на каждое зерно"
    )
    assert calls["readiness"][0]["period_end"] == s.derive_period(D.date()).date3, (
        "period_end поезда — правая граница периода основного зерна (та же, что передастся capture)"
    )


def test_train_passes_the_bundle_to_every_grain(monkeypatch, tmp_path) -> None:
    """(М2) Все три argv несут `--readiness` с путём бандла; файл существует и несёт as_of поезда."""
    as_of = D.replace(hour=8, minute=31)
    env, calls = _patch_run(monkeypatch, tmp_path, as_of)
    env.update(BALANCES_CAPTURE="1", SALES_CAPTURE="1")
    _patch_three_grain_versions(monkeypatch, as_of)
    assert s.run(env) == 0
    bundle = env["FINPLAN_READINESS_BUNDLE"]
    assert len(calls["argv"]) == 3, "должны стартовать все три зерна"
    for argv in calls["argv"]:
        assert "--readiness" in argv, f"argv без флага бандла: {argv}"
        assert argv[argv.index("--readiness") + 1] == bundle
    payload = json.loads(Path(bundle).read_text(encoding="utf-8"))
    assert payload["schema"] == 1
    assert payload["decision"]["as_of"] == as_of.isoformat()
    assert payload["readiness"]["overall"] == "passed"


def test_failed_train_verdict_blocks_all_three_grains(monkeypatch, tmp_path) -> None:
    """(М2, критерий 5) FAILED-вердикт: ни одно зерно не стартует, журнал `readiness_failed`, rc 17."""
    as_of = D.replace(hour=8, minute=31)
    verdict = ReadinessVerdict(
        stability=CheckResult("stability", "failed", "стабильность не достигнута"),
        propagation=CheckResult("propagation", "passed", "все таблицы доехали"),
        thresholds=CheckResult("thresholds", "passed", "as_of в пределах порогов"),
        decided_at=as_of,
    )
    env, _ = _patch_run(monkeypatch, tmp_path, as_of, verdict=verdict)
    env.update(BALANCES_CAPTURE="1", SALES_CAPTURE="1")
    monkeypatch.setattr(
        train_grains.subprocess, "Popen",
        lambda *a, **k: pytest.fail("зерна не должны стартовать при FAILED-вердикте поезда"),
    )
    assert s.run(env) == s.EXIT_READINESS_FAILED == 17
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["status"] == "readiness_failed"
    assert "stability" in rec["reason"] and "стабильность" in rec["reason"]
    assert rec["grain"] is None and rec["capture_exit_code"] is None, (
        "отказ готовности поезда — ДО зерён: ни зерна, ни кода сабпроцесса"
    )


def test_train_readiness_exception_is_journaled_and_grains_do_not_start(monkeypatch, tmp_path) -> None:
    """(М2, FR-011) Отказ готовности исключением (давность, код 12): та же запись `readiness_failed`,
    код исключения, зерна не стартуют — сегодня тот же отказ приходил кодом сабпроцесса."""
    from src.models.errors import StaleDataError

    import src.capture.service as service

    def stale(*a, **k):
        raise StaleDataError("as_of старее границы запрашиваемого периода")

    as_of = D.replace(hour=8, minute=31)
    env, _ = _patch_run(monkeypatch, tmp_path, as_of)
    env.update(BALANCES_CAPTURE="1", SALES_CAPTURE="1")
    monkeypatch.setattr(service, "check_readiness", stale)
    monkeypatch.setattr(
        train_grains.subprocess, "Popen",
        lambda *a, **k: pytest.fail("зерна не должны стартовать при отказе готовности поезда"),
    )
    assert s.run(env) == 12  # StaleDataError.exit_code — как сегодня от сабпроцесса
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["status"] == "readiness_failed"
    assert "StaleDataError" in rec["reason"]


def test_each_grain_record_is_written_at_its_own_step_moment(monkeypatch, tmp_path) -> None:
    """(М2, FR-009) `recorded_at` трёх записей — моменты завершения СВОИХ шагов: различны, возрастают."""
    as_of = D.replace(hour=8, minute=31)
    clock = Clock()
    env, _ = _patch_run(monkeypatch, tmp_path, as_of, clock=clock)
    env.update(BALANCES_CAPTURE="1", SALES_CAPTURE="1")
    _patch_three_grain_versions(monkeypatch, as_of)
    assert s.run(env) == 0
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["ok", "balances_ok", "sales_ok"]
    moments = [r["recorded_at"] for r in recs]
    assert len(set(moments)) == 3, "записи трёх зерён несут один момент (прихода батча), а не свои"
    assert moments == sorted(moments), "recorded_at не возрастает по шагам поезда"
    arrival_at = _arrival().server_time_at_end.isoformat()
    assert all(m > arrival_at for m in moments), "recorded_at не моложе прихода батча — шаг не прожит"


def test_failure_record_marks_the_moment_after_its_subprocess(monkeypatch, tmp_path) -> None:
    """(М2, FR-009) Запись об отказе зерна — момент ПОСЛЕ его сабпроцесса, не момент прихода батча."""
    as_of = D.replace(hour=8, minute=31)
    clock = Clock()
    env, _ = _patch_run(monkeypatch, tmp_path, as_of, capture_rc=17, clock=clock)
    assert s.run(env) == 17
    rec = s.read_records(env["FINPLAN_SYNC_JOURNAL"])[-1]
    assert rec["status"] == "capture_failed"
    assert rec["recorded_at"] > _arrival().server_time_at_end.isoformat(), (
        "recorded_at отказа равен моменту прихода батча — момент шага не зафиксирован"
    )


# ── сторож ───────────────────────────────────────────────────────────────────────────────────────

OK_LIVE = CheckResult("propagation", "passed", "")
OK_LAG = {"limit_hours": 24.0, "over_limit": [], "pairs_checked": 4}


def _records(last: datetime) -> list[dict]:
    return [{"recorded_at": last.isoformat(), "run_date": last.date().isoformat(), "status": "ok",
             "as_of": last.isoformat()}]


def _register(*moments: datetime) -> list[datetime]:
    return list(moments)


def test_watchdog_green_when_register_is_fresh() -> None:
    """Истина — регистр (вариант А): сегодняшний принятый слепок + сегодняшняя запись журнала."""
    today_as_of = D.replace(hour=8, minute=31)
    v = s.evaluate_watchdog(
        _records(D.replace(hour=8, minute=35)), D.replace(hour=12),
        register_as_of=_register(today_as_of), liveness=OK_LIVE, lag=OK_LAG,
    )
    assert not v.red


def test_watchdog_red_when_register_is_stale_even_if_journal_is_fresh() -> None:
    """Расхождение журнала и регистра решает РЕГИСТР: прогон «ходил», а слепок не принят — красный."""
    yesterday = datetime(2026, 9, 28, 8, 31)
    v = s.evaluate_watchdog(
        _records(D.replace(hour=8, minute=35)), D.replace(hour=12),
        register_as_of=_register(yesterday), liveness=OK_LIVE, lag=OK_LAG,
    )
    assert v.red
    assert {c.name for c in v.checks if c.status == "failed"} == {"fresh_register"}


def test_watchdog_red_when_register_unreachable() -> None:
    """GET /batches не отвечен — наблюдение не состоялось: красный, а не тихий зелёный."""
    v = s.evaluate_watchdog(
        _records(D.replace(hour=8, minute=35)), D.replace(hour=12),
        register_as_of=None, liveness=OK_LIVE, lag=OK_LAG,
    )
    assert v.red
    assert {c.name for c in v.checks if c.status == "failed"} == {"fresh_register"}


def test_watchdog_green_on_empty_journal_when_register_is_fresh() -> None:
    """Потерянный кэш раннера (пустой журнал) НЕ красит сторож при свежем регистре (вариант А)."""
    v = s.evaluate_watchdog(
        [], D.replace(hour=12),
        register_as_of=_register(D.replace(hour=8, minute=31)), liveness=OK_LIVE, lag=OK_LAG,
    )
    assert not v.red


def test_watchdog_red_when_journal_exists_but_schedule_did_not_run_today() -> None:
    """Журнал ходил и перестал: красный даже при свежем регистре (его мог обновить ручной прогон)."""
    yesterday_rec = _records(datetime(2026, 9, 28, 8, 35))
    v = s.evaluate_watchdog(
        yesterday_rec, D.replace(hour=12),
        register_as_of=_register(D.replace(hour=8, minute=31)), liveness=OK_LIVE, lag=OK_LAG,
    )
    assert v.red and {c.name for c in v.checks if c.status == "failed"} == {"schedule_alive"}


def test_watchdog_red_on_dead_liveness_and_on_overdue_lag() -> None:
    recs = _records(D.replace(hour=8, minute=35))
    reg = _register(D.replace(hour=8, minute=31))
    dead = CheckResult("propagation", "failed", "0 из 20")
    assert s.evaluate_watchdog(recs, D.replace(hour=12), register_as_of=reg, liveness=dead, lag=OK_LAG).red
    lag = {"limit_hours": 24.0, "over_limit": [{"document": "X"}], "pairs_checked": 4}
    assert s.evaluate_watchdog(recs, D.replace(hour=12), register_as_of=reg, liveness=OK_LIVE, lag=lag).red


# ── чтение регистра: GET /batches (вариант А, фикстуры без сети) ─────────────────────────────────
# Подставные учётные данные собираются выражением, а не строковым литералом — по правилу
# `secret-scan` (тот же приём, что tests/unit/test_publish_idempotency.py).

_STUB_CREDENTIAL = "x" * 8
_STUB_JWT = "stub.jwt.from-mock-transport"


class _Settings:
    base_url = "https://service.invalid"
    user = "кто-то"
    password = _STUB_CREDENTIAL
    token: str | None = None
    timeout_seconds = 5.0


def _batch(capture_id: int, as_of: str, status: str = "accepted", grain: str = "summary") -> dict:
    return {"capture_id": capture_id, "as_of": as_of, "status": status, "grain": grain, "row_count": 10}


def _client(handler) -> object:
    import httpx

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="https://service.invalid")


def _login_ok(request: httpx.Request) -> httpx.Response | None:
    """Логин-ветка фикстуры: готовый токен всем запросам с путём `/auth/login`."""
    if request.url.path.endswith("/auth/login"):
        return httpx.Response(200, json={"access_token": _STUB_JWT})
    return None


def test_fetch_accepted_as_of_single_page_with_login_flow() -> None:
    import httpx

    seen_auth = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/auth/login"):
            seen_auth.append(request)
            return httpx.Response(200, json={"access_token": _STUB_JWT})
        assert request.url.params["grain"] == "summary"
        assert request.url.params["limit"] == "50"
        assert request.headers["Authorization"] == f"Bearer {_STUB_JWT}"
        return httpx.Response(200, json=[
            _batch(37, "2026-09-24T08:31:41"),
            _batch(36, "2026-08-25T08:59:55", grain="detail"),
            _batch(35, "2026-08-19T08:57:38", status="rejected"),
        ])

    out = s.fetch_accepted_as_of(_Settings(), client=_client(handler))
    assert seen_auth, "без токена клиент обязан войти логином"
    assert out == [datetime(2026, 9, 24, 8, 31, 41)]  # только accepted нужной гранулярности


def test_fetch_accepted_as_of_pages_until_short_page() -> None:
    import httpx

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        early = _login_ok(request)
        if early is not None:
            return early
        offset = int(request.url.params["offset"])
        calls.append(offset)
        page = [_batch(1000 + offset + i, "2026-09-29T08:31:41") for i in range(3)]
        if offset >= 6:
            page = page[:1]  # короткая страница — конец
        return httpx.Response(200, json={"items": page})  # обёртка тоже допустима

    out = s.fetch_accepted_as_of(_Settings(), client=_client(handler), page_size=3)
    assert calls == [0, 3, 6]
    assert len(out) == 7


def test_fetch_accepted_as_of_fails_loud_on_unexpected_shape() -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        early = _login_ok(request)
        if early is not None:
            return early
        return httpx.Response(200, json={"unexpected": True})

    with pytest.raises(ValueError, match="неожиданная форма"):
        s.fetch_accepted_as_of(_Settings(), client=_client(handler))


def test_fetch_accepted_as_of_uses_ready_token_without_login() -> None:
    import httpx

    class _TokenSettings(_Settings):
        token = _STUB_JWT

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {_STUB_JWT}"
        return httpx.Response(200, json=[_batch(1, "2026-11-02T08:10:00")])

    out = s.fetch_accepted_as_of(_TokenSettings(), client=_client(handler))
    assert out == [datetime(2026, 11, 2, 8, 10)]


def test_non_batch_as_of_source_does_not_signal() -> None:
    meta = _meta(D.replace(hour=23, minute=0))
    meta.as_of_source = "latest"
    rec = s.build_record(recorded_at=D, status="ok", arrival=_arrival(), window=WINDOW, meta=meta)
    assert rec["batch_closed_at"] is None and rec["deviation"]["status"] == "not_applicable"
