"""Свежесть и as_of — фича 003, FR-005, FR-018, FR-019, FR-031 и поправка 2026-08-06 (FR-032…FR-036).

Правило `as_of = MIN` **отменено** конституцией 1.2.0: момент диктуют НЕ-откатываемые источники
(снимки и upsert-агрегаты), потому что их нельзя откатить, а `as_of` ниже их момента создаёт смешанный
срез внутри одной формулы. Тесты ниже фиксируют новое правило и то, что старое поведение больше
невозможно (`--as-of` раньше момента снимка отклоняется).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from src.config.settings import AsOfThresholds, MissingSettingError
from src.db.freshness import assert_cut_columns_present, decide_as_of
from src.models.errors import FreshnessError, StaleDataError
from src.models.freshness import SourceFreshness

NOW = datetime(2026, 8, 4, 12, 6, 46)
TH = AsOfThresholds(error_hours=24, warn_hours=12)


def _f(
    table: str,
    minutes_ago: int | None,
    kind: str = "fact",
    load_mode: str = "incremental",
    touched_minutes_ago: int | None = None,
) -> SourceFreshness:
    return SourceFreshness(
        table=table,
        kind=kind,  # type: ignore[arg-type]
        vintage=None if minutes_ago is None else NOW - timedelta(minutes=minutes_ago),
        measured_at=NOW,
        in_as_of=(kind == "fact"),
        load_mode=load_mode,  # type: ignore[arg-type]
        last_touch=(
            None if touched_minutes_ago is None else NOW - timedelta(minutes=touched_minutes_ago)
        ),
    )


# --- Правило 12: as_of = MAX(watermark) по не-откатываемым -----------------------------------------

def test_as_of_is_max_over_non_rollbackable() -> None:
    """`as_of` задаёт самый НОВЫЙ не-откатываемый источник, а не самый отставший фактовый (FR-032)."""
    freshness = (
        _f("Документы.Заявка", 24),
        _f("РегистрыНакопления.РезервированиеТоваровСоСклада", 237),
        _f("РегистрыНакопления.ОстаткиЗаявок.Итоги", 230, load_mode="snapshot"),
        _f("РегистрыНакопления.РазмещениеВПланы.Обороты", 226, load_mode="upsert_aggregate"),
        _f("Справочники.КлассификаторВидовПланов", 141_000, kind="dimension"),
    )
    d = decide_as_of(freshness, "strict", TH)
    assert d.as_of == NOW - timedelta(minutes=226)
    assert d.limiting_tables == ("РегистрыНакопления.РазмещениеВПланы.Обороты",)
    assert d.source == "max_non_rollbackable"


def test_upsert_aggregate_watermark_wins_over_its_insert_time() -> None:
    """У upsert-агрегата момент определяет `last_touch`: строки переписываются, `AdmInserted` — нет."""
    freshness = (
        _f("РегистрыНакопления.ОстаткиЗаявок.Итоги", 100, load_mode="snapshot"),
        _f(
            "РегистрыНакопления.РазмещениеВПланы.Обороты", 5_000,
            load_mode="upsert_aggregate", touched_minutes_ago=60,
        ),
    )
    d = decide_as_of(freshness, "strict", TH)
    assert d.as_of == NOW - timedelta(minutes=60)


def test_fallback_to_min_when_nothing_is_frozen() -> None:
    """Если все источники откатываемы — единственный общий момент это MIN их watermark'ов."""
    freshness = (_f("Документы.Заявка", 10), _f("РегистрыНакопления.ОстаткиЗаявок", 60))
    d = decide_as_of(freshness, "strict", TH)
    assert d.as_of == NOW - timedelta(minutes=60)
    assert d.source == "min_incremental"


def test_dimension_is_reported_but_not_limiting() -> None:
    freshness = (_f("Документы.Заявка", 10), _f("Справочники.Склады", 5760, kind="dimension"))
    d = decide_as_of(freshness, "strict", TH)
    assert d.as_of == NOW - timedelta(minutes=10)
    assert [f.table for f in d.dimension_freshness()] == ["Справочники.Склады"]
    assert len(d.freshness) == 2, "свежесть справочника обязана попасть в аудит (FR-015)"


# --- Остаточные разрывы (FR-036) -------------------------------------------------------------------

def test_residual_gap_is_measured_per_source() -> None:
    """Разрыв `as_of − watermark` печатается по каждому источнику, а не сводится к одному числу."""
    freshness = (
        _f("РегистрыНакопления.ОстаткиЗаявок.Итоги", 230, load_mode="snapshot"),
        _f("РегистрыНакопления.РазмещениеВПланы.Обороты", 226, load_mode="upsert_aggregate"),
        _f("РегистрыНакопления.РезервированиеТоваровСоСклада", 237),
        _f("Документы.Заявка", 5),
    )
    d = decide_as_of(freshness, "strict", TH)
    gaps = {g.table: g.gap_seconds for g in d.residual_gaps}
    assert gaps == {
        "РегистрыНакопления.ОстаткиЗаявок.Итоги": 4 * 60,
        "РегистрыНакопления.РезервированиеТоваровСоСклада": 11 * 60,
    }, "источник новее as_of разрыва не имеет — он отсекается"
    assert d.max_gap_seconds == 11 * 60
    assert any("ОСТАТОЧНАЯ НЕСОГЛАСОВАННОСТЬ" in w for w in d.warnings)


# --- Отказы и пороги -------------------------------------------------------------------------------

def test_empty_fact_table_is_hard_error() -> None:
    """Неопределимая свежесть фактовой таблицы → отказ, а не «молча считаем свежей» (FR-005)."""
    freshness = (_f("Документы.Заявка", 10), _f("Документы.КорректировкаЗаявки", None))
    with pytest.raises(FreshnessError, match="КорректировкаЗаявки"):
        decide_as_of(freshness, "strict", TH)


def test_empty_dimension_table_is_tolerated() -> None:
    freshness = (_f("Документы.Заявка", 10), _f("Справочники.Склады", None, kind="dimension"))
    assert decide_as_of(freshness, "strict", TH).as_of == NOW - timedelta(minutes=10)


def test_cli_as_of_must_not_be_earlier_than_frozen_sources() -> None:
    """FR-032a: `--as-of` раньше момента снимка вернул бы ровно тот смешанный срез, что отменён."""
    freshness = (
        _f("РегистрыНакопления.ОстаткиЗаявок.Итоги", 230, load_mode="snapshot"),
        _f("РегистрыНакопления.РезервированиеТоваровСоСклада", 237),
    )
    with pytest.raises(FreshnessError, match="раньше момента не-откатываемых"):
        decide_as_of(freshness, "strict", TH, cli_as_of=NOW - timedelta(minutes=237))


def test_cli_as_of_at_or_after_frozen_moment_is_accepted() -> None:
    freshness = (
        _f("РегистрыНакопления.ОстаткиЗаявок.Итоги", 230, load_mode="snapshot"),
        _f("РегистрыНакопления.РезервированиеТоваровСоСклада", 237),
    )
    explicit = NOW - timedelta(minutes=200)
    d = decide_as_of(freshness, "strict", TH, cli_as_of=explicit)
    assert (d.as_of, d.source) == (explicit, "cli")


def test_cli_as_of_from_the_future_is_rejected() -> None:
    freshness = (_f("Документы.Заявка", 10),)
    with pytest.raises(FreshnessError, match="новее серверного времени"):
        decide_as_of(freshness, "strict", TH, cli_as_of=NOW + timedelta(minutes=1))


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
            _f("РегистрыНакопления.ОстаткиЗаявок.Итоги", 237, load_mode="snapshot"),
        ),
        "strict",
        TH,
    )
    assert any("утренний батч" in w for w in d.warnings)


def test_vintage_newer_than_measurement_is_rejected() -> None:
    with pytest.raises(ValueError, match="новее момента замера"):
        SourceFreshness(
            table="Документы.Заявка", kind="fact",
            vintage=NOW + timedelta(minutes=1), measured_at=NOW,
        )


def test_last_touch_newer_than_measurement_is_rejected() -> None:
    with pytest.raises(ValueError, match="новее момента замера"):
        SourceFreshness(
            table="Документы.Заявка", kind="fact", vintage=NOW, measured_at=NOW,
            last_touch=NOW + timedelta(minutes=1),
        )


def test_warn_threshold_above_error_threshold_is_rejected() -> None:
    with pytest.raises(MissingSettingError):
        AsOfThresholds(error_hours=12, warn_hours=24)


# --- Колонка оси отсечки (конституция 1.4.0) -------------------------------------------------------

def test_missing_cut_column_stops_the_run() -> None:
    """Нет `AdmInserted` — прогон падает, а не читает таблицу целиком.

    Молчаливое чтение без отсечки пропустило бы строки, которых на `as_of` не существовало; по числам
    такое ослабление не видно.
    """
    with pytest.raises(FreshnessError, match="колонка оси отсечки"):
        assert_cut_columns_present(frozenset())


def test_cut_columns_present_passes_on_real_registry() -> None:
    from src.config.source_registry import REGISTRY

    assert_cut_columns_present(frozenset(t.name for t in REGISTRY))
