"""Свежесть и as_of — фича 003, FR-001…FR-005, FR-018, FR-019, FR-031."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from src.config.settings import AsOfThresholds, MissingSettingError
from src.db.freshness import decide_as_of
from src.models.errors import FreshnessError, StaleDataError
from src.models.freshness import SourceFreshness

NOW = datetime(2026, 8, 4, 12, 6, 46)
TH = AsOfThresholds(error_hours=24, warn_hours=12)


def _f(
    table: str,
    minutes_ago: int | None,
    kind: str = "fact",
    load_mode: str = "incremental",
) -> SourceFreshness:
    return SourceFreshness(
        table=table,
        kind=kind,  # type: ignore[arg-type]
        vintage=None if minutes_ago is None else NOW - timedelta(minutes=minutes_ago),
        measured_at=NOW,
        in_as_of=(kind == "fact"),
        load_mode=load_mode,
    )


def test_as_of_is_min_over_fact_only() -> None:
    """as_of = MIN по фактовым; справочник трёхмесячной давности НЕ опускает as_of (research §1)."""
    freshness = (
        _f("Документы.Заявка", 24),
        _f("РегистрыНакопления.РезервированиеТоваровСоСклада", 237),
        _f("Справочники.КлассификаторВидовПланов", 141_000, kind="dimension"),
    )
    d = decide_as_of(freshness, "strict", TH)
    assert d.as_of == NOW - timedelta(minutes=237)
    assert d.limiting_tables == ("РегистрыНакопления.РезервированиеТоваровСоСклада",)
    assert d.source == "min_fact"


def test_dimension_is_reported_but_not_limiting() -> None:
    freshness = (_f("Документы.Заявка", 10), _f("Справочники.Склады", 5760, kind="dimension"))
    d = decide_as_of(freshness, "strict", TH)
    assert d.as_of == NOW - timedelta(minutes=10)
    assert [f.table for f in d.dimension_freshness()] == ["Справочники.Склады"]
    assert len(d.freshness) == 2, "свежесть справочника обязана попасть в аудит (FR-015)"


def test_empty_fact_table_is_hard_error() -> None:
    """Неопределимая свежесть фактовой таблицы → отказ, а не «молча считаем свежей» (FR-005)."""
    freshness = (_f("Документы.Заявка", 10), _f("Документы.КорректировкаЗаявки", None))
    with pytest.raises(FreshnessError, match="КорректировкаЗаявки"):
        decide_as_of(freshness, "strict", TH)


def test_empty_dimension_table_is_tolerated() -> None:
    freshness = (_f("Документы.Заявка", 10), _f("Справочники.Склады", None, kind="dimension"))
    assert decide_as_of(freshness, "strict", TH).as_of == NOW - timedelta(minutes=10)


def test_cli_as_of_wins_and_must_not_be_newer_than_min() -> None:
    freshness = (_f("Документы.Заявка", 10), _f("РегистрыНакопления.ОстаткиЗаявок", 60),)
    explicit = NOW - timedelta(minutes=90)
    d = decide_as_of(freshness, "strict", TH, cli_as_of=explicit)
    assert (d.as_of, d.source) == (explicit, "cli")

    with pytest.raises(FreshnessError, match="новее"):
        decide_as_of(freshness, "strict", TH, cli_as_of=NOW - timedelta(minutes=5))


def test_stale_beyond_error_threshold_raises() -> None:
    freshness = (_f("Документы.Заявка", 25 * 60),)
    with pytest.raises(StaleDataError, match="порога отказа"):
        decide_as_of(freshness, "strict", TH)


def test_stale_beyond_warn_threshold_warns_only() -> None:
    d = decide_as_of((_f("Документы.Заявка", 13 * 60),), "strict", TH)
    assert d.as_of is not None
    assert any("порога предупреждения" in w for w in d.warnings)


def test_as_of_older_than_period_end_raises() -> None:
    """Отчитываться за период, данных по которому в BI ещё нет, нельзя (FR-019)."""
    freshness = (_f("Документы.Заявка", 60),)
    with pytest.raises(StaleDataError, match="границы запрашиваемого периода"):
        decide_as_of(freshness, "strict", TH, period_end=NOW.date() + timedelta(days=1))


def test_latest_policy_has_no_as_of_and_is_marked_inconsistent() -> None:
    d = decide_as_of((_f("Документы.Заявка", 10),), "latest", TH)
    assert d.as_of is None and d.source == "none"
    assert d.is_consistent_slice is False
    assert any("НЕСОГЛАСОВАННЫЙ СРЕЗ" in w for w in d.warnings)


def test_daily_batch_warning_is_emitted() -> None:
    """FR-031: деградация as_of до утреннего батча обязана быть видна, а не выглядеть нормой."""
    d = decide_as_of(
        (
            _f("Документы.Заявка", 10),
            _f("РегистрыНакопления.РезервированиеТоваровСоСклада", 237),
        ),
        "strict",
        TH,
    )
    assert any("утренний батч" in w for w in d.warnings)


def test_snapshot_newer_than_as_of_is_disclosed() -> None:
    """Снимок нельзя откатить → остаточная несогласованность MUST быть раскрыта (research §1)."""
    d = decide_as_of(
        (
            _f("РегистрыНакопления.РезервированиеТоваровСоСклада", 237),
            _f("РегистрыНакопления.ОстаткиЗаявок.Итоги", 230, load_mode="snapshot"),
        ),
        "strict",
        TH,
    )
    assert any("ОСТАТОЧНАЯ НЕСОГЛАСОВАННОСТЬ" in w for w in d.warnings)
    assert any("ОстаткиЗаявок.Итоги" in w for w in d.warnings)


def test_vintage_newer_than_measurement_is_rejected() -> None:
    with pytest.raises(ValueError, match="новее момента замера"):
        SourceFreshness(
            table="Документы.Заявка", kind="fact",
            vintage=NOW + timedelta(minutes=1), measured_at=NOW,
        )


def test_warn_threshold_above_error_threshold_is_rejected() -> None:
    with pytest.raises(MissingSettingError):
        AsOfThresholds(error_hours=12, warn_hours=24)
