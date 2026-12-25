"""Движок исполнения зерён поезда (М3, фича 011): параллельность, изоляция падений, таймауты.

Два уровня:
- **движок** (`train_grains.run_grain_tasks`) — напрямую: порядок запуска/завершения, политики,
  таймаут, эхо-блоки (INV-161-1/2/5/6);
- **поезд** (`scheduled.run`) — записи журнала, итоговый код «худшее из зерён» (INV-161-3/4),
  включая критерий 3 мандата: зерно упало на publish с кодом 19 — поезд ждёт остальных.

БД не нужна: процессы подменяются фейками, часы/сон — тоже. Фикстуры поезда переиспользуются из
`test_scheduled_capture` (одна точка правды для окружения `run`).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

import src.capture.scheduled as s
import src.capture.train_grains as tg
from src.capture.train_grains import GrainResult, GrainTask, run_grain_tasks
from tests.unit.test_scheduled_capture import (
    D,
    Clock,
    _meta,
    _patch_run,
    _patch_three_grain_versions,
)

P = pytest.MonkeyPatch  # только для аннотаций


# ── резолверы режимов и таймаута (T001/T009) ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, True),                       # умолчание — параллельный режим поезда (М3)
        ({"TRAIN_PARALLEL": "1"}, True),
        ({"TRAIN_PARALLEL": "0"}, False), # откат: CI-переменная без правки кода
        ({"TRAIN_PARALLEL": "мусор"}, False),  # fail-safe — в последовательный
        ({"TRAIN_PARALLEL": " "}, True),  # пустое значение = умолчанию
    ],
)
def test_resolve_parallel_table(env: dict, expected: bool) -> None:
    assert s._resolve_parallel(env) is expected


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, 90.0),                       # дефолт: здоровое зерно ≤ ~35 мин, трёхкратный запас
        ({"TRAIN_GRAIN_TIMEOUT_MINUTES": "120.5"}, 120.5),
        ({"TRAIN_GRAIN_TIMEOUT_MINUTES": "0"}, None),   # осознанное выключение
        ({"TRAIN_GRAIN_TIMEOUT_MINUTES": "-5"}, None),
        ({"TRAIN_GRAIN_TIMEOUT_MINUTES": "мусор"}, None),  # опечатка — страховка выключена, не молча подменена
        ({"TRAIN_GRAIN_TIMEOUT_MINUTES": "nan"}, None),  # review 162, nit 2: числом разбирается, таймаутом быть не может
        ({"TRAIN_GRAIN_TIMEOUT_MINUTES": "inf"}, None),
        ({"TRAIN_GRAIN_TIMEOUT_MINUTES": ""}, 90.0),
    ],
)
def test_resolve_grain_timeout_table(env: dict, expected: float | None) -> None:
    assert s._resolve_grain_timeout_minutes(env) == expected


def test_module_docstring_documents_the_timeout_code() -> None:
    """Код 34 назван в таблице кодов модуля — оператор красной джобы ищет значение именно там."""
    assert "34" in (s.__doc__ or "") and "таймаут" in (s.__doc__ or "")


# ── движок: фейки процессов ───────────────────────────────────────────────────────────────────


class _FakeClock:
    """Монотонные часы движка: сон «ждёт» 100 с за интервал опроса — таймаут наступает за 1–2 итерации."""

    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += 100.0


def _engine_tasks(tmp_path: Path) -> list[GrainTask]:
    logs = tmp_path / "logs"
    return [
        GrainTask(name="summary", argv=["fake", "summary"], log_path=logs / "summary.log"),
        GrainTask(name="balances", argv=["fake", "balances"], log_path=logs / "balances.log"),
        GrainTask(name="sales", argv=["fake", "sales"], log_path=logs / "sales.log"),
    ]


def _engine_popen(monkeypatch, events: list, *, rc_by: dict | None = None,
                  delay: dict | None = None, write_log: dict | None = None):
    """Фейк `subprocess.Popen` движка: имя зерна — последний элемент argv; `rc_by`/`delay` —
    поведение по зерну (`delay` — сколько первых poll'ов молчат: имитация долгого зерна);
    `write_log` — строки, которые «зерно» пишет в свой журнал-файл (проверка эха)."""

    class FakePopen:
        def __init__(self, argv, stdout=None, stderr=None, **kwargs):
            self.name = argv[-1]
            events.append(("launch", self.name))
            self._target_rc = (rc_by or {}).get(self.name, 0)
            self._rc: int | None = None
            self._polls = 0
            self.killed = False
            self.waited = False
            if stdout is not None and write_log:
                stdout.write((write_log.get(self.name, "")).encode("utf-8"))

        def poll(self):
            if self._rc is not None:
                return self._rc
            self._polls += 1
            if self._polls <= (delay or {}).get(self.name, 0):
                return None
            self._rc = self._target_rc
            return self._rc

        def kill(self) -> None:
            self.killed = True
            self._rc = 1
            events.append(("kill", self.name))

        def wait(self) -> int:
            self.waited = True
            events.append(("wait", self.name))
            return self._rc if self._rc is not None else 0

    monkeypatch.setattr(tg.subprocess, "Popen", FakePopen)
    return FakePopen


# ── движок: параллельная политика (INV-161-1, US1) ────────────────────────────────────────────


def test_parallel_launches_all_before_any_completion(monkeypatch, tmp_path) -> None:
    """(М3, INV-161-1) Параллельно: старты ВСЕХ зерён предшествуют любому завершению — сумма
    путей стала максимумом. Мутация M1 «дождись перед запуском следующего» обязана краснеть:
    запуски и завершения — в ОДНОМ потоке событий (раздельные списки не видели порядка —
    выжившая мутация круга 1: `events` содержал только launch, `events[:3]` истинно тавтологически)."""
    events: list = []
    _engine_popen(monkeypatch, events)

    def on_complete(result: GrainResult) -> bool:
        events.append(("complete", result.task.name))
        return False

    results = run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                              timeout_minutes=None, on_complete=on_complete)
    launches = [name for kind, name in events if kind == "launch"]
    assert launches == ["summary", "balances", "sales"]
    assert events[:3] == [("launch", "summary"), ("launch", "balances"), ("launch", "sales")], (
        "запуски всех зерён предшествуют любому завершению — иначе параллель выродилась в цепочку"
    )
    assert [r.task.name for r in results] == ["summary", "balances", "sales"]


def test_parallel_failure_does_not_stop_others(monkeypatch, tmp_path) -> None:
    """(М3, INV-161-5) Падение balances (rc=19, публикация) не останавливает summary и sales:
    поезд ждёт всех — регистр допускает произвольный порядок, зерна порознь безопасны."""
    events: list = []
    _engine_popen(monkeypatch, events, rc_by={"balances": 19})
    failed: list = []

    def on_complete(result: GrainResult) -> bool:
        if result.task.name == "balances":
            failed.append(result.rc)
            return True
        return False

    results = run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                              timeout_minutes=None, on_complete=on_complete)
    assert failed == [19]
    assert [r.task.name for r in results] == ["summary", "balances", "sales"], "все зерна доработали"
    launches = [name for kind, name in events if kind == "launch"]
    assert launches == ["summary", "balances", "sales"]


# ── движок: последовательная политика (INV-161-5', US4) ───────────────────────────────────────


def test_sequential_waits_each_before_next_launch(monkeypatch, tmp_path) -> None:
    """(М3) `TRAIN_PARALLEL=0`: запусти одно — дождись — следующее; порядок чередуется строго."""
    events: list = []
    _engine_popen(monkeypatch, events)

    def on_complete(result: GrainResult) -> bool:
        events.append(("complete", result.task.name))
        return False

    run_grain_tasks(_engine_tasks(tmp_path), parallel=False,
                    timeout_minutes=None, on_complete=on_complete)
    assert events == [
        ("launch", "summary"), ("complete", "summary"),
        ("launch", "balances"), ("complete", "balances"),
        ("launch", "sales"), ("complete", "sales"),
    ]


def test_sequential_stops_chain_on_failure(monkeypatch, tmp_path) -> None:
    """(М3, US4) Последовательная цепочка: упавшее зерно останавливает запуск последующих —
    ранняя семантика до М3 (откат TRAIN_PARALLEL=0 воспроизводит её)."""
    events: list = []
    _engine_popen(monkeypatch, events, rc_by={"summary": 17})

    def on_complete(result: GrainResult) -> bool:
        events.append(("complete", result.task.name))
        return result.task.name == "summary"

    results = run_grain_tasks(_engine_tasks(tmp_path), parallel=False,
                              timeout_minutes=None, on_complete=on_complete)
    assert [r.task.name for r in results] == ["summary"], "balances/sales не стартуют"
    assert ("launch", "balances") not in events


# ── движок: таймаут зерна (INV-161-6, US4) ────────────────────────────────────────────────────


def test_timeout_kills_only_the_slow_grain(monkeypatch, tmp_path, capsys) -> None:
    """(М3, INV-161-6) Превысившее зерно убито (timed_out, причина у поезда), остальные
    дорабатывают сами. Мутация M4 «таймаут не убивает» обязана краснеть."""
    clock = _FakeClock()
    monkeypatch.setattr(tg, "time", clock)
    events: list = []
    _engine_popen(monkeypatch, events, delay={"balances": 10**6})
    seen: list = []

    def on_complete(result: GrainResult) -> bool:
        seen.append((result.task.name, result.timed_out, result.rc))
        return result.timed_out

    results = run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                              timeout_minutes=1.0, on_complete=on_complete)
    by_name = {r.task.name: r for r in results}
    assert by_name["balances"].timed_out and by_name["balances"].rc == 1
    assert not by_name["summary"].timed_out and not by_name["sales"].timed_out
    # summary/sales завершились ДО убийства balances: их события раньше таймаут-завершения
    assert seen[0][0] != "balances" and seen[1][0] != "balances"
    # длительность убитого зерна больше таймаута, мгновенных — меньше
    assert by_name["balances"].duration_seconds >= 60.0
    assert by_name["summary"].duration_seconds < 60.0
    # (окно 162, review 161 nit 1) заголовок эха несёт пометку «, таймаут» только у убитого зерна
    out = capsys.readouterr().out
    assert "━━━ balances: вывод зерна (rc=1, таймаут, " in out
    assert "━━━ summary: вывод зерна (rc=0, " in out and "━━━ sales: вывод зерна (rc=0, " in out

def test_echo_blocks_are_contiguous_and_carry_m4_lines(monkeypatch, tmp_path, capsys) -> None:
    """(М3, INV-161-2 + критерий 4) Вывод зерна попадает в stdout поезда ОДНИМ непрерывным
    блоком между своими метками; строки времени фаз/групп М4 («время=NN с») проходят дословно.
    Мутация M5 «эхо стримится вперемешку» обязана краснеть."""
    events: list = []
    _engine_popen(monkeypatch, events, write_log={
        "summary": "выгрузка SQL: 522062 строк\nсвёртка: 1038 строк\n",
        "balances": "фаза 1 агрегаты: время=302 с\nгруппа Ост: время=63 с\n",
        "sales": "факт продаж прочитан: 117489 строк\n",
    })

    def on_complete(result: GrainResult) -> bool:
        return False

    run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                    timeout_minutes=None, on_complete=on_complete)
    out = capsys.readouterr().out
    for grain, needle in (
        ("summary", "выгрузка SQL: 522062 строк"),
        ("balances", "группа Ост: время=63 с"),
        ("sales", "факт продаж прочитан: 117489 строк"),
    ):
        header = out.index(f"━━━ {grain}: вывод зерна")
        footer = out.index(f"━━━ {grain}: конец вывода")
        assert header < out.index(needle) < footer, f"строка {needle!r} вне блока зерна {grain}"
    # блоки не пересекаются: границы вложенности не чередуются
    boundaries = []
    for grain in ("summary", "balances", "sales"):
        boundaries.append((out.index(f"━━━ {grain}: вывод зерна"), +1))
        boundaries.append((out.index(f"━━━ {grain}: конец вывода"), -1))
    depth = 0
    for pos, delta in sorted(boundaries):
        depth += delta
        assert depth in (0, 1), "блоки вывода зерён переплетаются"


def test_engine_returns_results_in_task_order_regardless_of_completion(monkeypatch, tmp_path) -> None:
    """(М3) Результаты — в порядке ЗАДАЧ поезда (summary → balances → sales), а не завершения:
    итоговый код и сводка читают детерминированный порядок."""
    events: list = []
    _engine_popen(monkeypatch, events, delay={"summary": 3})  # основное зерно — самое долгое
    completions: list = []

    def on_complete(result: GrainResult) -> bool:
        completions.append(result.task.name)
        return False

    results = run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                              timeout_minutes=None, on_complete=on_complete)
    assert completions != ["summary", "balances", "sales"], "фикстура должна давать иной порядок завершения"
    assert [r.task.name for r in results] == ["summary", "balances", "sales"]


# ── поезд: итоговый код «худшее из зерён» (INV-161-4, US2) ────────────────────────────────────


def _grain_of_argv(argv: list) -> str:
    if "capture-balances" in argv:
        return "balances"
    if "capture-sales" in argv:
        return "sales"
    return argv[argv.index("--grain") + 1]


def _patch_train_popen(monkeypatch, *, rc_by: dict, delay: dict | None = None,
                       clock: Clock | None = None, calls: dict | None = None):
    """Фейк зерён для `scheduled.run` поверх `_patch_run`: коды/задержки по зерну; события
    запуска (launch) — порядок политики; argv пишется в `calls["argv"]` (симметрия FakePopen)."""

    class TrainPopen:
        def __init__(self, argv, stdout=None, stderr=None, **kwargs):
            self.name = _grain_of_argv(argv)
            self._target_rc = rc_by.get(self.name, 0)
            self._rc: int | None = None
            self._polls = 0
            self.killed = False
            self.events.append(("launch", self.name))
            if calls is not None:
                calls["argv"].append(list(argv))

        events: list = []

        def poll(self):
            if self._rc is not None:
                return self._rc
            self._polls += 1
            if self._polls <= (delay or {}).get(self.name, 0):
                return None
            if clock is not None:
                clock.t += 600.0
            self._rc = self._target_rc
            return self._rc

        def kill(self) -> None:
            self.killed = True
            self._rc = 1

        def wait(self) -> int:
            return self._rc if self._rc is not None else 0

    TrainPopen.events = []
    monkeypatch.setattr(tg.subprocess, "Popen", TrainPopen)
    return TrainPopen


def _train_env(monkeypatch, tmp_path, as_of: datetime, **kwargs):
    env, calls = _patch_run(monkeypatch, tmp_path, as_of)
    env.update(BALANCES_CAPTURE="1", SALES_CAPTURE="1")
    _patch_three_grain_versions(monkeypatch, as_of)
    return env, calls


def test_train_exit_is_the_first_failed_grain_in_train_order(monkeypatch, tmp_path) -> None:
    """(М3, INV-161-4) Итог — код первого упавшего В ПОРЯДКЕ ПОЕЗДА (summary → balances → sales),
    не числовой максимум и не «кто раньше упал». Мутация M3 обязана краснеть."""
    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    _patch_train_popen(monkeypatch, rc_by={"summary": 17, "balances": 19, "sales": 33})
    assert s.run(env) == 17, "код основного зерна — первого в порядке поезда, а не максимум (33)"
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["capture_failed", "balances_failed", "sales_failed"]


def test_train_exit_balances_19_when_only_balances_fails(monkeypatch, tmp_path) -> None:
    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    _patch_train_popen(monkeypatch, rc_by={"balances": 19})
    assert s.run(env) == 19
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["ok", "balances_failed", "sales_ok"]


def test_train_waits_for_the_publish19_grain_and_keeps_others(monkeypatch, tmp_path) -> None:
    """(М3, критерий 3 мандата) Зерно balances «висит на публикации» (код 19, долгий poll М1б):
    поезд ждёт его ДО КОНЦА — summary и sales успевают завершиться и записаться раньше."""
    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    popen = _patch_train_popen(monkeypatch, rc_by={"balances": 19}, delay={"balances": 4})
    assert s.run(env) == 19
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    # записи — в порядке ЗАВЕРШЕНИЯ: мгновенные summary/sales раньше зависшего balances
    assert [r["status"] for r in recs] == ["ok", "sales_ok", "balances_failed"]
    # поезд не бросил остальных на полпути: обе записи стоят ДО записи зависшего зерна
    launches = [name for kind, name in popen.events if kind == "launch"]
    assert launches == ["summary", "balances", "sales"], "все зерна стартовали одновременно"


def test_train_exit_moment_signal_only_without_failures(monkeypatch, tmp_path) -> None:
    """(М3, FR-009) 30 (жёлтый CI) выдаётся только если ни одно зерно не упало — сбой важнее
    сигнала; все успешны + момент вне окна → 30; все успешны и в окне → 0."""
    late = D.replace(hour=11, minute=40)  # вне наблюдаемого окна → moment_signal основного зерна
    env, _ = _train_env(monkeypatch, tmp_path, late)
    _patch_train_popen(monkeypatch, rc_by={})
    assert s.run(env) == s.EXIT_MOMENT_SIGNAL == 30
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["moment_signal", "balances_ok", "sales_ok"]


def test_train_exit_failure_suppresses_moment_signal(monkeypatch, tmp_path) -> None:
    late = D.replace(hour=11, minute=40)
    env, _ = _train_env(monkeypatch, tmp_path, late)
    _patch_train_popen(monkeypatch, rc_by={"sales": 33})
    assert s.run(env) == 33, "падение зерна глушит жёлтый сигнал — как цепочка до М3"


def test_train_all_ok_exit_0(monkeypatch, tmp_path) -> None:
    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    _patch_train_popen(monkeypatch, rc_by={})
    assert s.run(env) == 0
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["ok", "balances_ok", "sales_ok"]
    assert recs[0]["version_is_new"] is True


def test_train_no_version_codes_per_grain(monkeypatch, tmp_path) -> None:
    """(М3) rc=0 без версии: шаговые коды 1/32/33 сохраняются (по зерну), итог — «худшее»."""
    import src.capture.store as store_mod
    from types import SimpleNamespace

    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    _patch_train_popen(monkeypatch, rc_by={})
    reads = {"summary": 0}

    def latest(grain):
        if grain == "summary":
            reads["summary"] += 1
            if reads["summary"] == 1:
                return None
        return None if grain == "balances" else _meta(as_of, "sales")

    monkeypatch.setattr(store_mod, "LocalCaptureStore", lambda root: SimpleNamespace(latest=latest))
    assert s.run(env) == s.EXIT_BALANCES_FAILED, "balances rc=0 без версии — шаговый код 32"
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["ok", "balances_failed", "sales_ok"]
    assert recs[1]["reason"] == "balances_capture_failed"


def test_train_journal_follows_completion_order(monkeypatch, tmp_path) -> None:
    """(М3, INV-161-3) Записи журнала — в порядке ЗАВЕРШЕНИЯ зерён (sales → balances → summary),
    `recorded_at` каждой — момент её зерна; сводка и итоговый код — в порядке поезда."""
    as_of = D.replace(hour=8, minute=31)
    clock = Clock()
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    _patch_train_popen(monkeypatch, rc_by={}, delay={"summary": 3}, clock=clock)
    assert s.run(env) == 0
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["balances_ok", "sales_ok", "ok"], (
        "записи идут в порядке завершения (задержанный summary — последним), "
        "а не в порядке поезда"
    )
    moments = [r["recorded_at"] for r in recs]
    assert moments == sorted(moments), "recorded_at не возрастает с завершениями"


def test_train_sequential_mode_stops_chain_like_before_m3(monkeypatch, tmp_path) -> None:
    """(М3, US4) TRAIN_PARALLEL=0: упавшее основное зерно останавливает поезд ДО старта
    balances/sales — семантика цепочки до М3 (откат CI-переменной)."""
    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    env.update(TRAIN_PARALLEL="0")
    popen = _patch_train_popen(monkeypatch, rc_by={"summary": 17})
    assert s.run(env) == 17
    launches = [name for kind, name in popen.events if kind == "launch"]
    assert launches == ["summary"], "последующие зерна не стартуют (ранняя семантика)"
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["capture_failed"]


def test_train_sequential_all_ok_indistinguishable_from_before(monkeypatch, tmp_path) -> None:
    """(М3, US4) Последовательный успешный поезд: те же записи/порядок/код, что до М3 —
    откат не меняет контракт журнала."""
    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    env.update(TRAIN_PARALLEL="0")
    _patch_train_popen(monkeypatch, rc_by={})
    assert s.run(env) == 0
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["ok", "balances_ok", "sales_ok"]


def test_train_timeout_journalizes_reason_and_exit_34(monkeypatch, tmp_path, capsys) -> None:
    """(М3, FR-010) Таймаут зерна: запись с причиной grain_timeout, итоговый код 34, остальные
    зерна дорабатывают. Мутация M7 «34 не участвует в худшем» обязана краснеть."""
    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    env.update(TRAIN_GRAIN_TIMEOUT_MINUTES="0.01")  # 0,6 с: реальные часы теста дают таймаут быстро
    popen = _patch_train_popen(monkeypatch, rc_by={}, delay={"balances": 10**6})
    assert s.run(env) == s.EXIT_GRAIN_TIMEOUT == 34
    recs = s.read_records(env["FINPLAN_SYNC_JOURNAL"])
    assert [r["status"] for r in recs] == ["ok", "sales_ok", "balances_failed"]
    assert "grain_timeout" in recs[2]["reason"] and "0.01" in recs[2]["reason"]
    launches = [name for kind, name in popen.events if kind == "launch"]
    assert launches == ["summary", "balances", "sales"]
    # (окно 162, review 161 nit 1/4) сводка несёт пометку «, таймаут»; capture_exit_code — код kill
    assert "balances: rc=1, таймаут, " in capsys.readouterr().out
    assert recs[2]["capture_exit_code"] == 1, "код таймаут-зерна — код kill (фейк даёт 1), не код захвата"


def test_train_summary_prints_final_summary(monkeypatch, tmp_path, capsys) -> None:
    """(М3, FR-006/критерий 4) Финальная сводка: по строке на зерно (код, длительность, статус) и
    итоговый код поезда — читаемая точка после эхо-блоков."""
    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    _patch_train_popen(monkeypatch, rc_by={"balances": 19})
    assert s.run(env) == 19
    out = capsys.readouterr().out
    assert "━━━ ПОЕЗД: сводка ━━━" in out
    for grain, status in (("summary", "ok"), ("balances", "balances_failed"), ("sales", "sales_ok")):
        assert f"{grain}: rc=" in out and f"запись журнала: {status}" in out
    assert "итоговый код поезда: 19" in out


# ── симметрия М2 в новом движке (INV-161-7): бандл всем трём ───────────────────────────────────


def test_train_all_three_grains_carry_the_single_bundle(monkeypatch, tmp_path) -> None:
    """(М3, INV-161-7/FR-002) Один бандл readiness читают все три зерна: argv каждого несёт
    `--readiness` с путём бандла (механика М2 не сломана параллельностью)."""
    as_of = D.replace(hour=8, minute=31)
    env, calls = _train_env(monkeypatch, tmp_path, as_of)
    _patch_train_popen(monkeypatch, rc_by={}, calls=calls)
    assert s.run(env) == 0
    bundle = env["FINPLAN_READINESS_BUNDLE"]
    assert len(calls["argv"]) == 3
    for argv in calls["argv"]:
        assert argv[argv.index("--readiness") + 1] == bundle
    assert Path(bundle).exists()
    assert json.loads(Path(bundle).read_text(encoding="utf-8"))["decision"]["as_of"] == as_of.isoformat()


# ── уборка зерён при исключении, дубль имён, пометки таймаута (окно 162; review 161) ──────────


def test_engine_kills_and_waits_active_grains_when_on_complete_raises(monkeypatch, tmp_path) -> None:
    """(окно 162, review 161 should_fix 1) Исключение в `on_complete` (падение записи журнала):
    ещё работавшие зерна убиты И дожданы, исключение переброшено — поезд не оставляет тяжёлые
    вычитки жить дальше себя. Мутации «finally без kill» и «kill без wait» обязаны краснеть."""
    events: list = []
    _engine_popen(monkeypatch, events, delay={"balances": 10**6, "sales": 10**6})

    def on_complete(result: GrainResult) -> bool:
        raise RuntimeError("журнал поезда не записался")

    with pytest.raises(RuntimeError, match="журнал поезда не записался"):
        run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                        timeout_minutes=None, on_complete=on_complete)
    assert [name for kind, name in events if kind == "launch"] == ["summary", "balances", "sales"]
    # summary к этому моменту завершён и выбыл из active; balances/sales — ещё работали
    assert sorted(name for kind, name in events if kind == "kill") == ["balances", "sales"], (
        "работавшие зерна не убиты при исключении"
    )
    assert sorted(name for kind, name in events if kind == "wait") == ["balances", "sales"], (
        "убитые зерна не дожданы — на POSIX это зомби до выхода родителя"
    )


def test_engine_kills_active_grains_on_keyboard_interrupt(monkeypatch, tmp_path) -> None:
    """(окно 162) Ctrl+C в момент завершения зерна (внутри `on_complete`): активные зерна убиты и
    дожданы, `KeyboardInterrupt` переброшен — прерывание не глушится и не оставляет сирот."""
    events: list = []
    _engine_popen(monkeypatch, events, delay={"balances": 10**6, "sales": 10**6})

    def on_complete(result: GrainResult) -> bool:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                        timeout_minutes=None, on_complete=on_complete)
    assert sorted(name for kind, name in events if kind == "kill") == ["balances", "sales"]
    assert sorted(name for kind, name in events if kind == "wait") == ["balances", "sales"]


def test_engine_kills_the_launched_grain_when_the_next_launch_fails(monkeypatch, tmp_path) -> None:
    """(окно 162) `_launch` второго зерна бросил (mkdir/open/Popen — OSError): первое уже запущено
    и ещё работает — убито и дождано, `OSError` переброшен."""
    events: list = []
    _engine_popen(monkeypatch, events, delay={"summary": 10**6})
    real_launch = tg._launch

    def launch(task: GrainTask) -> tg._Active:
        if task.name == "balances":
            raise OSError("не осталось дескрипторов")
        return real_launch(task)

    monkeypatch.setattr(tg, "_launch", launch)
    with pytest.raises(OSError, match="дескрипторов"):
        run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                        timeout_minutes=None, on_complete=lambda _result: False)
    assert [name for kind, name in events if kind == "launch"] == ["summary"]
    assert [name for kind, name in events if kind == "kill"] == ["summary"]
    assert [name for kind, name in events if kind == "wait"] == ["summary"]


def test_engine_refuses_duplicate_task_names_in_sequential_mode_too(monkeypatch, tmp_path) -> None:
    """(окно 162, review 162) Та же валидация при `parallel=False`: дубли имён — отказ движка до
    любого запуска и в последовательной политике (там `active[name]` затирался бы так же, только
    позже). Мутация «проверка только в параллели» обязана краснеть."""
    events: list = []
    _engine_popen(monkeypatch, events)
    tasks = _engine_tasks(tmp_path)
    duplicate = GrainTask(
        name="summary", argv=["fake", "summary-2"], log_path=tmp_path / "logs" / "summary-2.log",
    )
    with pytest.raises(ValueError, match="'summary'"):
        run_grain_tasks([*tasks, duplicate], parallel=False,
                        timeout_minutes=None, on_complete=lambda _result: False)
    assert events == [], "ни один процесс не стартовал — в том числе первое зерно цепочки"
    assert not (tmp_path / "logs" / "summary-2.log").exists()


def test_engine_kill_of_an_exited_but_unpolled_grain_in_finally_is_a_no_op(monkeypatch, tmp_path) -> None:
    """(окно 162, review 162) Зерно уже завершилось, но `poll` его ещё не видел, когда соседний
    `on_complete` бросил: в `finally` оно получает `kill`/`wait` наравне с работающими — для
    завершившегося процесса `kill` — пустая операция (семантика `Popen.send_signal`: сначала
    `poll`), а `wait` обязателен (зомби до выхода родителя). Вторичного исключения нет,
    исходное переброшено. Мутация «завершившихся не ждут» обязана краснеть."""
    events: list = []
    fake = _engine_popen(monkeypatch, events, delay={"balances": 10**6})

    def kill_like_popen(self) -> None:
        if self.poll() is not None:
            return  # процесс уже завершился — сигнал не посылается
        self.killed = True
        self._rc = 1
        events.append(("kill", self.name))

    monkeypatch.setattr(fake, "kill", kill_like_popen)

    def on_complete(result: GrainResult) -> bool:
        raise KeyboardInterrupt  # первое же завершение (summary) обрывает поезд

    with pytest.raises(KeyboardInterrupt):
        run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                        timeout_minutes=None, on_complete=on_complete)
    # sales к этому моменту завершилось (poll вернул бы 0), но опрошено не было; balances — работало
    assert [name for kind, name in events if kind == "kill"] == ["balances"], (
        "работающее зерно убито; завершившемуся kill — пустая операция"
    )
    assert sorted(name for kind, name in events if kind == "wait") == ["balances", "sales"], (
        "жданы оба: зомби завершившегося зерна жив до выхода родителя"
    )


def test_engine_kills_all_active_grains_on_keyboard_interrupt_in_sleep(monkeypatch, tmp_path) -> None:
    """(окно 162, review 162) Ctrl+C в `sleep` poll-цикла (вне `on_complete`): все активные зерна
    убиты и дожданы, `KeyboardInterrupt` переброшен — не глушится. Мутация «прерывание
    проглочено» обязана краснеть."""
    events: list = []
    _engine_popen(monkeypatch, events, delay={"summary": 10**6, "balances": 10**6, "sales": 10**6})

    def interrupted(seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(tg.time, "sleep", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_grain_tasks(_engine_tasks(tmp_path), parallel=True,
                        timeout_minutes=None, on_complete=lambda _result: False)
    assert [name for kind, name in events if kind == "kill"] == ["summary", "balances", "sales"]
    assert [name for kind, name in events if kind == "wait"] == ["summary", "balances", "sales"]


def test_engine_refuses_duplicate_task_names_before_any_launch(monkeypatch, tmp_path) -> None:
    """(окно 162, review 161 should_fix 2) Два зерна с одним именем — отказ ДО запуска: иначе
    `active[name]` перезаписывает первый процесс, тот выпадает из опроса (зомби) и оба пишут в
    один журнал. Мутация «валидации нет» обязана краснеть."""
    events: list = []
    _engine_popen(monkeypatch, events)
    tasks = _engine_tasks(tmp_path)
    duplicate = GrainTask(
        name="balances", argv=["fake", "balances-2"], log_path=tmp_path / "logs" / "balances-2.log",
    )
    with pytest.raises(ValueError, match="'balances'"):
        run_grain_tasks([*tasks, duplicate], parallel=True,
                        timeout_minutes=None, on_complete=lambda _result: False)
    assert events == [], "ни один процесс не стартовал"
    assert not (tmp_path / "logs" / "balances-2.log").exists(), "журнал дубля не создан"


def test_duplicate_names_reports_each_repeated_name_once(tmp_path) -> None:
    tasks = _engine_tasks(tmp_path)
    again = GrainTask(name="sales", argv=["fake"], log_path=tmp_path / "again.log")
    assert tg.duplicate_names([*tasks, again, again]) == ["sales"]
    assert tg.duplicate_names(tasks) == []


@pytest.mark.parametrize(
    ("grain", "knob"),
    [("balances", "BALANCES_CAPTURE"), ("sales", "SALES_CAPTURE")],
    ids=["balances", "sales"],
)
def test_train_refuses_grain_name_colliding_with_a_step_before_launch(
    monkeypatch, tmp_path, caplog, grain, knob,
) -> None:
    """(окно 162, review 161 should_fix 2; review 162 should_fix 2) `CAPTURE_GRAIN=balances` +
    `BALANCES_CAPTURE=1` — два зерна «balances» (и симметрично `sales`/`SALES_CAPTURE`, окно 163,
    review 162 nit): поезд отказывает ДО ожидания батча, readiness и бандла (fail-fast конфигурации,
    правило окна 109) кодом 1, в журнале — какие имена и какие ручки; журнал поезда не тронут
    (решение (а) заморозки, nit 4). Мутации «проверка после ожидания» (шпион
    `wait_for_batch_arrival` падает) и «запись в журнал поезда» краснеют."""
    as_of = D.replace(hour=8, minute=31)
    env, calls = _train_env(monkeypatch, tmp_path, as_of)
    assert env[knob] == "1", "ручка шага включена — коллизия обязана сложиться"
    env.update(CAPTURE_GRAIN=grain)
    popen = _patch_train_popen(monkeypatch, rc_by={})
    monkeypatch.setattr(
        s, "wait_for_batch_arrival",
        lambda *a, **k: pytest.fail("коллизия имён отказывает ДО ожидания батча"),
    )
    with caplog.at_level("ERROR", logger="finplan"):
        assert s.run(env) == 1
    assert popen.events == [], "ни одно зерно не стартовало"
    assert calls["readiness"] == [], "readiness поезда не вычислялся"
    assert not Path(env["FINPLAN_READINESS_BUNDLE"]).exists(), "бандл не записан"
    assert not Path(env["FINPLAN_SYNC_JOURNAL"]).exists(), "журнал поезда не тронут"
    assert s.read_records(env["FINPLAN_SYNC_JOURNAL"]) == []
    assert f"'{grain}'" in caplog.text
    for knob in ("CAPTURE_GRAIN", "BALANCES_CAPTURE", "SALES_CAPTURE"):
        assert knob in caplog.text, f"в ошибке не названа ручка {knob}"


def test_non_numeric_timeout_is_disabled_with_a_warning(caplog) -> None:
    """(окно 162, review 161 nit 2) Нечисловое значение тайм-аута выключает страховку (решение
    осознанное) — но не молча: опечатка в CI-переменной видна в журнале поезда. Мутация
    «предупреждения нет» обязана краснеть; числовые и пустые значения журнал не шумят."""
    with caplog.at_level("WARNING", logger="finplan"):
        assert s._resolve_grain_timeout_minutes({"TRAIN_GRAIN_TIMEOUT_MINUTES": "мусор"}) is None
        # (review 162, nit 2) `nan`/`inf`: float их разбирает, но таймаутом они не бывают —
        # выключение то же и тоже не молча
        assert s._resolve_grain_timeout_minutes({"TRAIN_GRAIN_TIMEOUT_MINUTES": "nan"}) is None
        assert s._resolve_grain_timeout_minutes({"TRAIN_GRAIN_TIMEOUT_MINUTES": "inf"}) is None
    assert "мусор" in caplog.text and "TRAIN_GRAIN_TIMEOUT_MINUTES" in caplog.text
    assert "'nan'" in caplog.text and "'inf'" in caplog.text
    caplog.clear()
    with caplog.at_level("WARNING", logger="finplan"):
        for raw in ("", "0", "-5", "120.5"):
            s._resolve_grain_timeout_minutes({"TRAIN_GRAIN_TIMEOUT_MINUTES": raw})
    assert caplog.text == "", "осознанные значения предупреждением не сопровождаются"


@pytest.mark.parametrize(
    ("extra_env", "expected"),
    [
        # `CAPTURE_PUBLISH=0`: в schedule публикация включена по умолчанию и требует секретов
        # сервиса (`load_publisher_settings`); на состав имён зерён публикация не влияет.
        pytest.param(
            {"CI_PIPELINE_SOURCE": "schedule", "CAPTURE_PUBLISH": "0"},
            ["summary", "balances", "sales"],
            id="schedule-defaults",
        ),
        pytest.param({"CI_PIPELINE_SOURCE": "web"}, ["summary"], id="manual-defaults"),
        pytest.param(
            {"CI_PIPELINE_SOURCE": "web", "BALANCES_CAPTURE": "1", "SALES_CAPTURE": "1"},
            ["summary", "balances", "sales"],
            id="manual-both-knobs",
        ),
        pytest.param(
            {"CI_PIPELINE_SOURCE": "schedule", "CAPTURE_PUBLISH": "0", "BALANCES_CAPTURE": "0",
             "SALES_CAPTURE": "1"},
            ["summary", "sales"],
            id="schedule-balances-off",
        ),
        pytest.param(
            {"CI_PIPELINE_SOURCE": "web", "CAPTURE_GRAIN": "balances", "SALES_CAPTURE": "1"},
            ["balances", "sales"],
            id="manual-custom-primary",
        ),
    ],
)
def test_grain_names_on_entry_equal_the_spec_names(
    monkeypatch, tmp_path, extra_env, expected,
) -> None:
    """(окно 163, review 162 nit) Имена зерён на входе `run` (`_train_grain_names` — по ним поезд
    проверяет коллизию до ожидания батча) равны именам `specs`, из которых строится поезд, — для
    schedule-окружения и ручного. Раньше равенство держалось построением, без пина: при дрейфе
    с любой стороны сработала бы только страховка движка после readiness.

    Две стороны сверняются каждая с literals и между собой. Мутации «`_train_grain_names` читает
    другую ручку» (например, `BALANCES_CAPTURE` вместо `SALES_CAPTURE`) и «в `specs` шаг
    включается иначе, чем на входе» (например, условие `_resolve_sales` заменено на `True`)
    краснеют: первая — на сверке с `expected`, вторая — на сверке имён движка с `expected`
    (поезд не коллидирует, доходит до запуска и отдаёт не те имена)."""
    as_of = D.replace(hour=8, minute=31)
    env, _ = _train_env(monkeypatch, tmp_path, as_of)
    # Фикстура включает оба шага; здесь состав зерён задаётся только параметром — ручки,
    # не названные в нём, из env убраны (иначе тестируется фикстура, а не умолчания поезда).
    for knob in ("BALANCES_CAPTURE", "SALES_CAPTURE"):
        env.pop(knob, None)
    env.update(extra_env)
    grain = env.get("CAPTURE_GRAIN", "summary")

    on_entry = s._train_grain_names(env, grain)
    assert on_entry == expected, "имена на входе разошлись с ручками env"
    assert tg.duplicate_names(on_entry) == [], "наборы без коллизии — поезд дойдёт до движка"

    launched: list[list[str]] = []
    real_engine = s.run_grain_tasks

    def spy(tasks, *a, **k):
        launched.append([t.name for t in tasks])
        return real_engine(tasks, *a, **k)

    monkeypatch.setattr(s, "run_grain_tasks", spy)
    assert s.run(env) == 0, "все зерна успешны — поезд дошёл до движка"
    assert launched == [expected], "имена specs (через задачи движка) не равны именам на входе"


_CONTRACT = Path("specs/011-parallel-train-grains/contracts/train-grain-orchestration.md")


def test_contract_pins_the_timeout_mark_and_the_kill_code() -> None:
    """(окно 162, review 161 nit 1/4) Контракт оречестрации несёт то, что печатает код: пометка
    «, таймаут» в заголовке эха И в строке сводки; `capture_exit_code` таймаут-зерна — код kill
    (1/−9), не код захвата; нечисловый тайм-аут — предупреждение в журнал. Мутация «пометка
    убрана из контракта» обязана краснеть."""
    text = _CONTRACT.read_text(encoding="utf-8")
    assert text.count("rc=<rc>[, таймаут]") == 2, "пометка «, таймаут» — в заголовке эха и в сводке"
    assert "capture_exit_code" in text and "kill" in text, "код таймаут-зерна — код kill"
    assert "logger.warning" in text, "нечисловый тайм-аут — предупреждение в журнал"
