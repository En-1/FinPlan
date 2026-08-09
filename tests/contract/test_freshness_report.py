"""Контракт разделов отчёта о сверке (фича 003) — contracts/freshness-report.md, FR-015…FR-017, FR-022."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from src.models.freshness import (
    AsOfDecision,
    InvariantViolation,
    PropagationResult,
    SourceFreshness,
    SourceGap,
)
from src.reconcile.freshness_report import (
    render_all,
    render_as_of_header,
    render_freshness_table,
    render_invariant_diagnostics,
    render_propagation,
)

NOW = datetime(2026, 8, 4, 12, 6, 46)
AS_OF = datetime(2026, 8, 4, 8, 9, 43)

SNAPSHOT_AT = datetime(2026, 8, 4, 8, 16, 52)

FRESHNESS = (
    SourceFreshness("РегистрыНакопления.РезервированиеТоваровСоСклада", "fact", AS_OF, NOW, ("B6",)),
    SourceFreshness(
        "РегистрыНакопления.ОстаткиЗаявок.Итоги", "fact",
        SNAPSHOT_AT, NOW, ("B6",), load_mode="snapshot",
    ),
    SourceFreshness(
        "РегистрыНакопления.РазмещениеВПланы.Обороты", "fact",
        datetime(2026, 8, 4, 3, 0), NOW, ("B6", "B9a"), load_mode="upsert_aggregate",
        last_touch=SNAPSHOT_AT,
    ),
    SourceFreshness("Документы.Заявка", "fact", datetime(2026, 8, 4, 11, 42), NOW, ("B3",)),
    SourceFreshness(
        "Справочники.КлассификаторВидовПланов", "dimension",
        datetime(2026, 4, 27, 17, 25), NOW, ("ctx",), in_as_of=False,
    ),
    SourceFreshness("Документы.ПустаяТаблица", "dimension", None, NOW, ("ctx",), in_as_of=False),
)

# Действующее правило (поправка 2026-08-06): as_of = MAX(watermark) не-откатываемых источников,
# поэтому момент задают снимок и upsert-агрегат, а движения резерва имеют остаточный разрыв.
STRICT = AsOfDecision(
    policy="strict", as_of=SNAPSHOT_AT, source="max_non_rollbackable", measured_at=NOW,
    freshness=FRESHNESS,
    limiting_tables=(
        "РегистрыНакопления.ОстаткиЗаявок.Итоги",
        "РегистрыНакопления.РазмещениеВПланы.Обороты",
    ),
    warnings=("as_of = утренний батч, внутридневные изменения не учтены",),
    residual_gaps=(
        SourceGap(
            "РегистрыНакопления.РезервированиеТоваровСоСклада", "incremental",
            int((SNAPSHOT_AT - AS_OF).total_seconds()), AS_OF,
        ),
    ),
)

LATEST = AsOfDecision(
    policy="latest", as_of=None, source="none", measured_at=NOW, freshness=FRESHNESS,
    warnings=("НЕСОГЛАСОВАННЫЙ СРЕЗ — политика latest",),
)


def test_header_contains_all_required_fields() -> None:
    text = render_as_of_header(STRICT, error_hours=24, warn_hours=12, result_valid=True)
    for expected in (
        "=== Момент данных (as_of) ===",
        "2026-08-04 08:16:52",
        "политика             : strict",
        "источник as_of       : max_non_rollbackable",
        "as_of задали",
        "остаточный разрыв    : 1 источник(ов), максимум 7 мин 9 с",
        "результат валиден    : да",
        "ПРЕДУПРЕЖДЕНИЕ:",
        "порог warn 12 ч / отказ 24 ч",
    ):
        assert expected in text, expected


def test_header_states_the_rule_that_produces_as_of() -> None:
    """Правило `MIN` отменено: шапка обязана называть действующее (иначе читатель поймёт неверно)."""
    text = render_as_of_header(STRICT, error_hours=24, warn_hours=12, result_valid=True)
    assert "MAX по НЕ-откатываемым источникам" in text
    assert "MIN" not in text


def test_header_marks_invalid_result() -> None:
    text = render_as_of_header(STRICT, error_hours=24, warn_hours=12, result_valid=False)
    assert "НЕТ — свежесть изменилась к финалу" in text


def test_latest_policy_is_marked_in_header() -> None:
    text = render_as_of_header(LATEST, error_hours=24, warn_hours=12, result_valid=True)
    assert "не применён (политика latest)" in text
    assert "НЕСОГЛАСОВАННЫЙ СРЕЗ" in text


def test_freshness_table_orders_fact_first_and_stalest_on_top() -> None:
    lines = render_freshness_table(FRESHNESS).splitlines()[2:]
    kinds = [line.split()[0] for line in lines]
    assert kinds == ["fact", "fact", "fact", "fact", "dimension", "dimension"]
    assert "РезервированиеТоваровСоСклада" in lines[0], "самая отставшая фактовая — сверху"


def test_freshness_table_marks_dimensions_and_empty_tables() -> None:
    text = render_freshness_table(FRESHNESS)
    assert "(в as_of не входит)" in text
    assert "нет данных" in text, "пустая таблица печатается явно, а не как «свежая»"
    assert "snapshot" in text, "класс загрузки виден: снимок нельзя откатить"


def test_freshness_table_prints_class_and_residual_gap() -> None:
    """FR-033/FR-036: класс — рядом со свежестью; разрыв к `as_of` — по каждому источнику."""
    text = render_freshness_table(FRESHNESS, STRICT.as_of)
    assert "upsert_aggregate" in text, "класс upsert-агрегата обязан быть виден: он не отсекается"
    assert "+7 мин 9 с" in text, "остаточный разрыв движений резерва не должен замалчиваться"


def test_upsert_aggregate_watermark_is_its_last_touch() -> None:
    """У upsert-агрегата `AdmInserted` не отвечает на вопрос «на какой момент таблица актуальна»."""
    placement = next(f for f in FRESHNESS if f.table.endswith("Обороты"))
    assert placement.watermark == SNAPSHOT_AT
    assert placement.is_rollbackable is False


def test_propagation_section_reports_every_status() -> None:
    results = (
        PropagationResult("Документы.Заявка", "РегистрыНакопления.ОстаткиЗаявок", 20, 20),
        PropagationResult(
            "Документы.План", "РегистрыНакопления.РазмещениеВПланы.Обороты", 20, 0,
            oldest_missing=datetime(2026, 8, 3, 10, 22, 23),
        ),
        PropagationResult("Документы.КорректировкаЗаявки", "РегистрыНакопления.ОстаткиЗаявок", 0, 0),
    )
    text = render_propagation(results)
    assert "статус" in text
    assert "ok" in text and "lag" in text and "no_data" in text
    assert "старейший не доехавший: 2026-08-03 10:22:23" in text
    assert "проверка неинформативна" in text, "no_data не должен читаться как «всё хорошо»"


def test_invariant_diagnostics_empty_and_nonempty() -> None:
    assert "расхождений нет" in render_invariant_diagnostics(())
    v = InvariantViolation("row", "B6", Decimal(100), Decimal(58), key="req/nom")
    text = render_invariant_diagnostics((v,))
    assert "B6" in text and "req/nom" in text and "+42" in text


def test_render_all_keeps_section_order() -> None:
    text = render_all(STRICT, (), (), error_hours=24, warn_hours=12, result_valid=True)
    order = [
        text.index("=== Момент данных (as_of) ==="),
        text.index("=== Свежесть источников ==="),
        text.index("=== Доезд движений (propagation-check) ==="),
        text.index("=== Диагностика тождества баланса"),
    ]
    assert order == sorted(order)


def test_lag_of_empty_table_is_none() -> None:
    f = SourceFreshness("Пусто", "fact", None, NOW)
    assert f.lag_seconds is None and f.is_empty


def test_decision_lag_matches_measurement() -> None:
    assert STRICT.lag_seconds == int((NOW - SNAPSHOT_AT).total_seconds())
    assert LATEST.lag_seconds is None
    assert STRICT.measured_at - timedelta(seconds=STRICT.lag_seconds or 0) == SNAPSHOT_AT
