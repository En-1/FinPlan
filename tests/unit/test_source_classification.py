"""Классификация источников по измеренным признакам — FR-033, REQ-A1.

Числа в тестах — реальные замеры (2026-08-05/06), а не выдуманные: тест обязан падать, если критерий
классификации перестанет соответствовать наблюдаемому поведению BI.
"""

from __future__ import annotations

import pytest

from src.db.source_classification import (
    ClassificationCheck,
    SourceMetrics,
    assert_classification,
    classify,
    is_aggregate_name,
    render,
)
from src.models.errors import SourceClassError


def _m(
    table: str,
    rows: int,
    distinct_inserted: int,
    updated_in_place: int,
    closed_recent: int | None = None,
) -> SourceMetrics:
    return SourceMetrics(
        table=table,
        rows=rows,
        distinct_inserted=distinct_inserted,
        updated_in_place=updated_in_place,
        is_aggregate=is_aggregate_name(table),
        closed_period_updated_recently=closed_recent,
    )


# --- Снимки ----------------------------------------------------------------------------------------

def test_single_insert_time_means_snapshot() -> None:
    """`ОстаткиЗаявок.Итоги`: 50 838 строк, одно значение `AdmInserted` (замер 2026-08-06)."""
    assert classify(_m("РегистрыНакопления.ОстаткиЗаявок.Итоги", 50_838, 1, 0)) == "snapshot"


def test_plan_balances_totals_are_snapshot_too() -> None:
    assert classify(_m("РегистрыНакопления.ОстаткиПланов.Итоги", 602_248, 1, 0)) == "snapshot"


# --- Upsert-агрегаты ------------------------------------------------------------------------------

def test_mutating_aggregate_is_upsert_aggregate() -> None:
    """`РазмещениеВПланы.Обороты`: много `AdmInserted`, 83 % строк переписаны на месте."""
    metrics = _m("РегистрыНакопления.РазмещениеВПланы.Обороты", 379_258, 1_084, 313_368, 61_209)
    assert classify(metrics) == "upsert_aggregate"
    assert metrics.updated_share == pytest.approx(0.826, abs=0.001)


def test_aggregate_without_mutations_is_plain_incremental() -> None:
    """Агрегат, который только дописывается, откатывается отсечкой — он инкрементальный."""
    assert classify(_m("РегистрыНакопления.НечтоНовое.Обороты", 1000, 50, 0, 0)) == "incremental"


# --- Инкрементальные ------------------------------------------------------------------------------

def test_documents_stay_incremental_despite_mass_mutation() -> None:
    """Ключевой случай: в BI мутирует почти всё (98 % строк `Документы.Заявка`).

    Если бы классификация опиралась только на признак «строки мутируют», документы попали бы в
    не-откатываемые, отсечка перестала бы применяться, и `as_of` вообще потерял бы смысл. Различает
    классы природа строки: у документа строка — объект, у `.Итоги`/`.Обороты` — бакет периода.
    """
    assert classify(_m("Документы.Заявка", 2_572_432, 1_198, 2_520_816)) == "incremental"
    assert classify(_m("Документы.Заявка.Товары", 26_319_313, 1_198, 26_075_010)) == "incremental"


def test_movement_register_is_incremental() -> None:
    """Движения резерва: 895 суток загрузки, `AdmUpdated` пуст — строки не мутируют."""
    assert classify(_m("РегистрыНакопления.РезервированиеТоваровСоСклада", 202_552, 895, 0)) == (
        "incremental"
    )


def test_empty_table_is_not_silently_classified() -> None:
    """Пустая таблица → отказ: от класса зависят отсечка и `as_of`, догадка здесь недопустима."""
    with pytest.raises(SourceClassError, match="класс загрузки неопределим"):
        classify(_m("Документы.Пусто", 0, 0, 0))


# --- Сверка с реестром ----------------------------------------------------------------------------

def _check(declared: str, measured_metrics: SourceMetrics) -> ClassificationCheck:
    return ClassificationCheck(
        table=measured_metrics.table,
        declared=declared,  # type: ignore[arg-type]
        measured=classify(measured_metrics),
        metrics=measured_metrics,
    )


def test_mismatch_between_registry_and_reality_is_an_error() -> None:
    """Класс, разъехавшийся с реальностью, означает неверную отсечку — это отказ, а не замечание."""
    check = _check("incremental", _m("РегистрыНакопления.ОстаткиЗаявок.Итоги", 50_838, 1, 0))
    assert check.ok is False
    with pytest.raises(SourceClassError, match="не совпадает с измеренным"):
        assert_classification((check,))


def test_matching_classification_passes_and_is_rendered() -> None:
    checks = (
        _check("snapshot", _m("РегистрыНакопления.ОстаткиЗаявок.Итоги", 50_838, 1, 0)),
        _check(
            "upsert_aggregate",
            _m("РегистрыНакопления.РазмещениеВПланы.Обороты", 379_258, 1_084, 313_368, 61_209),
        ),
    )
    assert_classification(checks)  # не поднимает
    text = render(checks)
    assert "upsert_aggregate" in text and "snapshot" in text
    assert "РАСХОЖДЕНИЕ" not in text


def test_aggregate_name_detection() -> None:
    assert is_aggregate_name("РегистрыНакопления.ОстаткиПланов.Итоги")
    assert is_aggregate_name("РегистрыНакопления.РазмещениеВПланы.Обороты")
    assert not is_aggregate_name("Документы.Заявка.Товары")
