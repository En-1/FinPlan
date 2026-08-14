"""Три проверки завершённости синхронизации BI — FR-001, FR-002, SC-003.

Проба стабильности проверяется на подставном соединении: реальное ожидание 45 минут сделало бы
проверку исчерпания дедлайна невыполнимой, а без неё главный сценарий («батч так и не закончился»)
остался бы непокрытым.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from src.capture.model import CheckResult
from src.capture.readiness import (
    Probe,
    propagation_result,
    stability_probe,
    threshold_result,
    verdict,
)
from src.config.settings import CaptureProbeSettings, load_as_of_thresholds
from src.config.source_registry import SourceTable
from src.models.freshness import AsOfDecision, PropagationResult, SourceFreshness, SourceGap

TABLE = SourceTable("Документы.План.Товары", "fact", ("B1",))
NOW = datetime(2026, 8, 14, 9, 0, 0)


class FakeConnection:
    """Соединение, отдающее заранее заданную последовательность состояний источника."""

    def __init__(self, states: list[tuple[datetime | None, int]]) -> None:
        self.states = states
        self.calls = 0

    def next_state(self) -> tuple[datetime | None, int]:
        state = self.states[min(self.calls, len(self.states) - 1)]
        self.calls += 1
        return state


@pytest.fixture
def patched_probe(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Подменяет обращение к БД: `take_probe` берёт состояние из последовательности."""

    def _install(conn: FakeConnection) -> None:
        def fake_take_probe(
            _conn: Any, _tables: Any = None, _window_start: Any = None
        ) -> Probe:
            vintage, rows = conn.next_state()
            return Probe(
                taken_at=NOW,
                vintages={TABLE.name: vintage},
                row_counts={TABLE.name: rows},
            )

        monkeypatch.setattr("src.capture.readiness.take_probe", fake_take_probe)
        # Граница окна берётся с сервера; на подставном соединении её надо подменить — сама по себе она
        # проверяется отдельным тестом ниже.
        monkeypatch.setattr(
            "src.capture.readiness._window_start", lambda _conn: NOW - timedelta(hours=24)
        )

    return _install


def _settings(attempts: int = 3, deadline_minutes: float = 45.0) -> CaptureProbeSettings:
    return CaptureProbeSettings(
        interval_seconds=0.001, attempts=attempts, deadline_minutes=deadline_minutes
    )


# --- Проба стабильности ----------------------------------------------------------------------------

def test_two_identical_probes_pass(patched_probe: Any) -> None:
    conn = FakeConnection([(NOW, 100), (NOW, 100)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "passed"
    assert result.facts["probes_taken"] == 2


def test_changing_vintage_means_the_batch_is_still_running(patched_probe: Any) -> None:
    conn = FakeConnection([(NOW, 100), (datetime(2026, 8, 14, 9, 1), 100)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(attempts=2), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert "свежесть" in str(result.facts["changed_tables"])


def test_changing_row_count_alone_is_enough_to_fail(patched_probe: Any) -> None:
    """Ключевой сценарий: метка перестала расти, а строки той же меткой ещё дописываются.

    Замер: 8 377 строк `.Обороты` лежат ровно на одном значении `AdmInserted`. Проба по одной свежести
    объявила бы батч законченным в середине — именно поэтому счётчики входят в пробу.
    """
    conn = FakeConnection([(NOW, 100), (NOW, 108)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(attempts=2), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert "число строк" in str(result.facts["changed_tables"])


def test_attempts_are_exhausted_without_stabilization(patched_probe: Any) -> None:
    conn = FakeConnection([(NOW, 100), (NOW, 101), (NOW, 102), (NOW, 103)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(attempts=3), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert result.facts["reason"] == "attempts"


def test_deadline_stops_waiting(patched_probe: Any) -> None:
    """Дедлайн обязан прерывать ожидание, даже если попытки ещё остались."""
    conn = FakeConnection([(NOW, 100), (NOW, 101), (NOW, 102)])
    patched_probe(conn)
    settings = CaptureProbeSettings(
        interval_seconds=3600.0, attempts=10, deadline_minutes=1.0
    )
    result = stability_probe(conn, settings, sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert result.facts["reason"] == "deadline"


def test_probe_reports_success_facts(patched_probe: Any) -> None:
    """Успешная проверка тоже сохраняется: «не проводилась» и «прошла» обязаны различаться."""
    conn = FakeConnection([(NOW, 100), (NOW, 100)])
    patched_probe(conn)
    result = stability_probe(conn, _settings(), sleep=lambda _s: None)  # type: ignore[arg-type]
    assert result.facts["first_probe_at"] == NOW.isoformat()
    assert result.facts["changed_tables"] == []


# --- Доезд движений --------------------------------------------------------------------------------

def test_propagation_all_ok_passes() -> None:
    results = (PropagationResult("Документы.Заявка", "РН.ОстаткиЗаявок", 20, 20),)
    assert propagation_result(results).status == "passed"


def test_propagation_partial_lag_is_disclosed_not_blocking() -> None:
    """Частичный лаг раскрывается, но не отменяет версию.

    У пары `УстановкаМестаХранения → Резервирование` лаг измерен многократно (9/20 и 2026-08-04, и
    2026-08-14) и открыт у владельца BI (протокол приёмки, пункт 5). Требование «20 из 20» означало
    бы, что захват не состоится никогда — по причине, не связанной с качеством сегодняшних данных.
    """
    results = (PropagationResult("Документы.УстановкаМестаХранения", "РН.Резервирование", 20, 9),)
    result = propagation_result(results)
    assert result.status == "passed"
    assert "9/20" in result.detail, "лаг обязан быть назван, а не проглочен"


def test_propagation_full_stall_blocks_the_capture() -> None:
    """Ноль доехавших — ровно тот отказ, ради которого проверка вводилась (правило 9)."""
    results = (PropagationResult("Документы.План", "РН.РазмещениеВПланы.Обороты", 20, 0),)
    assert propagation_result(results).status == "failed"


def test_propagation_no_data_is_not_success() -> None:
    """«Свежих документов не нашлось» ничего не подтверждает — это не «всё хорошо»."""
    results = (PropagationResult("Документы.План", "РН.ОстаткиПланов.Итоги", 0, 0),)
    assert propagation_result(results).status == "failed"


def test_propagation_without_pairs_fails() -> None:
    assert propagation_result(()).status == "failed"


# --- Пороги свежести -------------------------------------------------------------------------------

def _decision(
    warnings: tuple[str, ...] = (),
    as_of: datetime | None = NOW,
    measured_at: datetime = NOW,
) -> AsOfDecision:
    freshness = (
        SourceFreshness(table=TABLE.name, kind="fact", vintage=NOW, measured_at=measured_at),
    )
    return AsOfDecision(
        policy="strict",
        as_of=as_of,
        source="max_non_rollbackable",
        measured_at=measured_at,
        freshness=freshness,
        limiting_tables=(TABLE.name,),
        warnings=warnings,
        residual_gaps=(SourceGap(TABLE.name, "incremental", 7),),
    )


def test_thresholds_pass_without_warnings() -> None:
    result = threshold_result(_decision(), load_as_of_thresholds(24, 12))
    assert result.status == "passed"
    assert result.facts["max_gap_seconds"] == 7


def test_staleness_warning_blocks_the_capture() -> None:
    """Версия, собранная на устаревших данных, объявляла бы момент, которому не соответствует."""
    result = threshold_result(_decision(measured_at=datetime(2026, 8, 15, 0, 0)), load_as_of_thresholds(24, 12))
    assert result.status == "failed"


def test_residual_gap_warning_does_not_block() -> None:
    """Остаточный разрыв неустраним по принципу IX: его измеряют и печатают, а не считают отказом.

    Замер 2026-08-14: 3 отставших источника, максимум 13 мин 43 с. Блокируй он захват — версия не
    собралась бы ни в один наблюдавшийся день.
    """
    warning = "ОСТАТОЧНАЯ НЕСОГЛАСОВАННОСТЬ: источников, отставших от as_of — 3, максимум 13 мин 43 с"
    result = threshold_result(_decision(warnings=(warning,)), load_as_of_thresholds(24, 12))
    assert result.status == "passed"
    assert result.facts["warnings"] == [warning], "разрыв обязан остаться в метаданных"


def test_missing_as_of_blocks_the_capture() -> None:
    assert threshold_result(_decision(as_of=None), load_as_of_thresholds(24, 12)).status == "failed"


# --- Вердикт ---------------------------------------------------------------------------------------

def _check(status: str) -> CheckResult:
    return CheckResult(name="x", status=status, detail="")  # type: ignore[arg-type]


def test_verdict_requires_all_three() -> None:
    assert verdict(_check("passed"), _check("passed"), _check("passed"), NOW).overall == "passed"
    assert verdict(_check("failed"), _check("passed"), _check("passed"), NOW).overall == "failed"
    assert verdict(_check("passed"), _check("failed"), _check("passed"), NOW).overall == "failed"
    assert verdict(_check("passed"), _check("passed"), _check("failed"), NOW).overall == "failed"


def test_verdict_lists_only_failures() -> None:
    result = verdict(_check("failed"), _check("passed"), _check("failed"), NOW)
    assert len(result.failures) == 2
    assert len(result.checks) == 3, "успешные проверки тоже сохраняются в аудите"


# --- Неподвижность окна наблюдения (находка code-review) -------------------------------------------

def test_probe_window_is_fixed_for_the_whole_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Граница окна вычисляется ОДИН раз и передаётся в обе пробы одним значением.

    Подвижная граница (`DATEADD(hour, -24, SYSDATETIME())` в каждом запросе) уменьшала бы счётчики сама
    собой: строки вчерашнего батча выпадали бы из окна между пробами. А поскольку вчерашний батч шёл в
    те же часы, что и сегодняшняя проба, выпадение приходилось бы ровно на окно наблюдения — захват
    отклонялся бы каждый день с «батч не стабилизировался».
    """
    seen: list[Any] = []

    def fake_take_probe(_conn: Any, _tables: Any = None, window_start: Any = None) -> Probe:
        seen.append(window_start)
        return Probe(taken_at=NOW, vintages={TABLE.name: NOW}, row_counts={TABLE.name: 100})

    monkeypatch.setattr("src.capture.readiness.take_probe", fake_take_probe)
    monkeypatch.setattr(
        "src.capture.readiness._window_start", lambda _conn: NOW - timedelta(hours=24)
    )
    stability_probe(object(), _settings(), sleep=lambda _s: None)  # type: ignore[arg-type]

    assert len(seen) == 2, "должно быть ровно две пробы"
    assert seen[0] == seen[1] is not None, "обе пробы обязаны смотреть в одно и то же окно"
